"""
Aegis Protocol — Hybrid Candidate Ranker & Reranker Engine
===========================================================
Ranks and reranks broad discovery candidates to select high-value sources for deep investigation.
Permutation-invariant two-pass ranking unifying:
- Production RelevanceGate orthogonal entity, intent, and hard-negative evaluation
- Pool-normalized BM25 lexical similarity over title + snippet + excerpt
- Institutional authority & source quality
- Freshness and recency
- Relevance-gated primary-source and content-depth bonuses
- Post-sort syndication & domain-diversity re-weighting (zero input-order bias)
"""

from __future__ import annotations

from collections import Counter
import math
import re
from typing import Any, Dict, List, Optional, Set

from backend.services.research.entity_resolver import entity_resolver
from backend.services.research.relevance_gate import relevance_gate
from backend.services.research.research_models import ContentDepth, EvidenceItem, SourceRole

_TOKEN_RE = re.compile(r"[^\W_]+")


def _pool_bm25(query: str, texts: List[str]) -> List[float]:
    """Lightweight deterministic BM25 over a candidate pool, normalized to [0.0, 1.0]."""
    if not texts or not query or not query.strip():
        return [0.0] * len(texts)
    docs = [Counter(_TOKEN_RE.findall((t or "").casefold())) for t in texts]
    q_terms = Counter(_TOKEN_RE.findall(query.casefold()))
    if not q_terms:
        return [0.0] * len(texts)
    lengths = [sum(d.values()) for d in docs]
    count = len(docs)
    avg_len = (sum(lengths) / count) or 1.0
    df = Counter(term for d in docs for term in d if term in q_terms)
    idf = {term: math.log1p((count - hits + 0.5) / (hits + 0.5)) for term, hits in df.items()}
    raw: List[float] = []
    for d, length in zip(docs, lengths):
        norm = 1.2 * (0.25 + 0.75 * length / avg_len)
        raw.append(sum(weight * (2.2 * d[term]) / (d[term] + norm) for term, weight in idf.items()))
    max_score = max(raw) if raw else 0.0
    if max_score <= 0.0:
        return [0.0] * len(texts)
    return [s / max_score for s in raw]


class CandidateReranker:
    """
    Reranker abstraction evaluating alignment between an investigation query/target
    and candidate evidence items.
    """

    def __init__(self, scoring_mechanism: str = "aegis_deterministic_reranker"):
        self.scoring_mechanism = scoring_mechanism

    def score(self, query: str, candidate: Any) -> float:
        """
        Calculates a real reranker score between query and candidate.
        Returns a float between 0.0 and 1.0.
        """
        title = getattr(candidate, "title", "") or (candidate.get("title", "") if isinstance(candidate, dict) else "")
        snippet = getattr(candidate, "snippet", "") or getattr(candidate, "content", "") or (candidate.get("snippet", "") if isinstance(candidate, dict) else "")
        url = getattr(candidate, "canonical_url", "") or getattr(candidate, "url", "") or (candidate.get("url", "") if isinstance(candidate, dict) else "")
        combined = f"{title} {snippet} {url}".strip()

        target_profile = entity_resolver.resolve_entity(query)
        ent_score, _, entity_rejection = entity_resolver.evaluate_entity_match(combined, target_profile)
        if entity_rejection or ent_score < 0.35:
            return round(max(0.02, ent_score * 0.3), 3)

        words = [w.lower() for w in re.findall(r"[a-zA-Z0-9]+", query) if len(w) >= 3]
        matched_words = sum(1 for w in words if w in combined.lower())
        lex_ratio = matched_words / len(words) if words else 0.50

        sq = candidate.get("source_quality_score", 0.50) if isinstance(candidate, dict) else getattr(candidate, "source_quality_score", 0.50)

        final_score = (ent_score * 0.50) + (lex_ratio * 0.35) + (sq * 0.15)
        return round(min(1.0, max(0.0, final_score)), 3)


class CandidateRanker(CandidateReranker):
    """
    Permutation-invariant pipeline ranker combining RelevanceGate orthogonal scores
    (entity, intent, hard-negative gates) with pool-normalized BM25 and authority.
    """

    def __init__(self):
        super().__init__(scoring_mechanism="aegis_hybrid_ranker")

    def _compute_recency(self, item: Any, reference_time: Optional[Any] = None) -> float:
        """Estimate recency score using TemporalGuard's continuous exponential decay."""
        from backend.services.research.temporal_guard import temporal_guard
        assessment = temporal_guard.evaluate(item, reference_time=reference_time)
        return assessment.recency_score

    def rank_candidates(
        self,
        candidates: List[EvidenceItem],
        target_name: str,
        intent: str = "",
        query_classes: Optional[List[str]] = None,
        domain: str = "general",
        reference_time: Optional[Any] = None,
        window_hours: Optional[float] = None,
    ) -> List[EvidenceItem]:
        """
        Calculates permutation-invariant candidate_score and returns items sorted descending.
        Pass 1 scores each candidate intrinsically via RelevanceGate + pool BM25 + authority.
        Pass 2 applies syndication and duplicate-domain attenuation in quality order so input
        order never affects rank 1.
        """
        if not candidates:
            return []

        query_text = intent.strip() if intent and intent.strip() else target_name
        pool_texts = [f"{item.title}. {item.snippet} {item.relevant_excerpt}".strip() for item in candidates]
        bm25_scores = _pool_bm25(query_text, pool_texts)

        base_scores: Dict[int, float] = {}

        for idx, item in enumerate(candidates):
            gate = relevance_gate.evaluate_item(
                item,
                target_entity=target_name,
                domain=domain,
                intent=intent,
                reference_time=reference_time,
                window_hours=window_hours,
            )
            bm25_norm = bm25_scores[idx]
            ent_score = float(gate.entity_score)
            gate_rel = float(gate.relevance_score)

            item.relevance_score = round(max(0.0, min(1.0, (0.65 * gate_rel) + (0.35 * bm25_norm))), 3)

            rec_score = float(gate.recency_score) if gate.recency_score is not None else self._compute_recency(item, reference_time=reference_time)
            item.recency_score = round(rec_score, 3)

            qual_score = float(getattr(item, "source_quality_score", 0.50) or 0.50)

            if domain == "trending" and (
                item.metadata.get("temporal_eligible") is False
                or item.metadata.get("rejection_stage") == "TEMPORAL_GATE_ERROR"
            ):
                base_scores[idx] = 0.0
                continue

            if not gate.is_accepted:
                # Preserve strict separation below accepted items while keeping entity-first ordering
                # so negative/stale pools still surface same-entity context above homographs.
                base_scores[idx] = max(0.0, (0.14 * ent_score) + (0.06 * gate_rel) + (0.01 * bm25_norm))
                continue

            on_topic = ent_score >= 0.50 and gate_rel >= 0.45
            primary_bonus = 0.04 if (on_topic and (item.primary_source or item.source_role == SourceRole.PRIMARY.value)) else 0.0
            clean_target_low = re.sub(r"\([^)]*\)", "", target_name or "").strip().lower()
            title_entity_bonus = 0.05 if (clean_target_low and len(clean_target_low) >= 3 and clean_target_low in (item.title or "").lower()) else 0.0
            depth_bonus = 0.0
            if on_topic:
                if item.content_depth in (ContentDepth.FULL_ARTICLE.value, ContentDepth.PRIMARY_DOCUMENT.value):
                    depth_bonus = 0.02
                elif item.content_depth == ContentDepth.PARTIAL_CONTENT.value:
                    depth_bonus = 0.01
            if item.content_depth == ContentDepth.HEADLINE_ONLY.value:
                depth_bonus -= 0.04

            score = (
                (0.56 * gate_rel)
                + (0.20 * bm25_norm)
                + (0.18 * ent_score)
                + (0.03 * qual_score)
                + (0.01 * rec_score)
                + primary_bonus
                + title_entity_bonus
                + depth_bonus
            )
            base_scores[idx] = score

        # Pass 1 deterministic ordering (completely independent of input list order)
        prelim_order = sorted(
            range(len(candidates)),
            key=lambda i: (-round(base_scores[i], 6), str(candidates[i].id)),
        )

        # Pass 2 diversity & wire-syndication attenuation in intrinsic-quality order
        seen_domains: Set[str] = set()
        seen_syndication_groups: Set[str] = set()
        final_scores: Dict[int, float] = {}

        for i in prelim_order:
            item = candidates[i]
            adj = base_scores[i]
            if adj > 0.0:
                domain_name = (item.source_domain or "").lower()
                if domain_name:
                    if domain_name in seen_domains:
                        adj -= 0.03
                    else:
                        seen_domains.add(domain_name)

                if item.independence_group and item.independence_group.startswith("wire_"):
                    if item.independence_group in seen_syndication_groups:
                        adj -= 0.18
                    else:
                        seen_syndication_groups.add(item.independence_group)

            final_score = max(0.0, round(adj, 4))
            final_scores[i] = final_score
            item.metadata["candidate_score"] = round(final_score, 3)
            item.metadata["ranking_mechanism"] = self.scoring_mechanism

        final_order = sorted(
            prelim_order,
            key=lambda i: (-final_scores[i], str(candidates[i].id)),
        )
        ranked = [candidates[i] for i in final_order]
        for rank_idx, item in enumerate(ranked):
            item.metadata["rank"] = rank_idx + 1
            if not getattr(item, "ranked_id", None):
                item.ranked_id = f"cand_rank_{item.id}"
        return ranked


candidate_ranker = CandidateRanker()
candidate_reranker = CandidateReranker()
