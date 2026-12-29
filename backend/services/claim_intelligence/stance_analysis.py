"""Passage-Level Stance and Grounding Engine.

Maps atomic claims to exact source passages, computing stance (SUPPORTS,
CONTRADICTS, MENTIONS, IRRELEVANT) with cryptographic byte hashes and
explicit corporate denial isolation (denials != proof of falsity).
"""
from __future__ import annotations

import hashlib
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from backend.services.claim_intelligence.models import (
    AtomicClaim,
    EvidenceLink,
    StanceType,
)

logger = logging.getLogger(__name__)

# Lexical cues for corporate denials
DENIAL_PATTERNS = [
    r"\b(denie[ds]?|denying|denial|refute[ds]?|refuting|reject[ds]?)\b",
    r"\b(categorically\s+refutes?|strongly\s+rejects?|firmly\s+denies?)\b",
    r"\b(spokesperson\s+.*?\s*(?:said|stated|clarified|noted)\s+that\s+no\b)",
    r"\b(?:stated|clarified|reiterated|confirmed)\s+that\s+no\s+[a-z0-9\-]+\s+(?:has\s+occurred|took\s+place|exists)\b",
    r"\b(unfounded\s+rumors?|baseless\s+claims?|false\s+reports?|completely\s+untrue)\b",
    r"\b(company\s+(?:clarified|stated|reiterated)\s+there\s+is\s+no\b)",
    r"\bno\s+(?:recall|subpoena|lawsuit|investigation|truth|basis)\b",
]

# Lexical cues for explicit corroboration / confirmation
CONFIRMATION_PATTERNS = [
    r"\b(confirmed|announces?|announced|issued\s+a\s+statement\s+confirming)\b",
    r"\b(regulatory\s+filing\s+(?:shows|indicates|reveals))\b",
    r"\b(official\s+notice|formal\s+recall|sec\s+filing|fda\s+warning)\b",
    r"\b(admitted|pleaded\s+guilty|settlement\s+agreement)\b",
]

# Lexical cues for contradiction / debunking
CONTRADICTION_PATTERNS = [
    r"\b(debunked|proven\s+false|fact\s+check\s+finds|fabricated)\b",
    r"\b(did\s+not\s+(?:occur|happen|recall|resign|file))\b",
    r"\b(no\s+evidence\s+(?:supports|indicates|shows))\b",
    r"\b(hoax|parody|satire|misleading\s+context)\b",
]


# Authoritative regulatory, public-health, and independent fact-checking hosts/labels
_NON_ISSUER_AUTHORITY_DOMAINS = (
    "fda.gov", "sec.gov", "cpsc.gov", "ftc.gov", "justice.gov", "doj.gov",
    "who.int", "cdc.gov", "nih.gov", "gov.uk", "rbi.org.in", "sebi.gov.in",
    "pib.gov.in", "reuters.com", "apnews.com", "snopes.com", "factcheck.org",
    "politifact.com", "altnews.in", "boomlive.in",
)
_NON_ISSUER_AUTHORITY_LABELS = (
    "fda", "u.s. fda", "sec", "cpsc", "ftc", "doj", "who", "world health organization",
    "cdc", "rbi", "sebi", "gov.uk", "reuters", "associated press", "snopes",
    "factcheck.org", "politifact", "alt news", "boom",
)


def _is_non_issuer_authority(publisher: str, source_url: str) -> bool:
    pub = (publisher or "").strip().lower()
    url = (source_url or "").strip().lower()
    if any(dom in url for dom in _NON_ISSUER_AUTHORITY_DOMAINS):
        return True
    return pub in _NON_ISSUER_AUTHORITY_LABELS or any(
        re.search(rf"\b{re.escape(lbl)}\b", pub) for lbl in ("fda", "sec", "cpsc", "ftc", "doj", "who", "cdc", "rbi", "sebi")
    )


class StanceAnalyzer:
    """Evaluates passage stance and provenance grounding against an atomic claim."""

    def evaluate_passage(
        self,
        claim: AtomicClaim,
        passage_text: str,
        source_id: str,
        source_url: str,
        publisher: str,
        full_source_text: Optional[str] = None,
        published_at: Optional[str] = None,
        primary_source: bool = False,
    ) -> EvidenceLink:
        """Evaluate how a passage relates to an atomic claim."""
        p_clean = (passage_text or "").strip()
        offsets = self._calculate_offsets(p_clean, full_source_text)
        
        stance, confidence, is_denial, temporal_match, rationale = self._analyze_stance(
            claim, p_clean, publisher, published_at, source_url
        )

        if offsets[0] < 0:
            stance, confidence, is_denial, rationale = StanceType.IRRELEVANT, 0.0, False, "Passage is not an exact substring of the capture."
        link = EvidenceLink.create(
            claim_id=claim.claim_id,
            source_id=source_id,
            source_url=source_url,
            publisher=publisher,
            passage_text=p_clean,
            passage_offsets=offsets,
            stance=stance,
            confidence=confidence,
            published_at=published_at,
            is_corporate_denial=is_denial,
            temporal_match=temporal_match,
            rationale=rationale,
        )
        link.primary_source = primary_source
        link.captured_text_sha256 = hashlib.sha256((full_source_text or p_clean).encode("utf-8")).hexdigest()
        return link

    def evaluate_source_passages(
        self,
        claim: AtomicClaim,
        passages: List[Dict[str, Any]],
    ) -> List[EvidenceLink]:
        """Evaluate a batch of passages against an atomic claim."""
        links: List[EvidenceLink] = []
        for p in passages:
            text = p.get("text") or p.get("passage_text") or p.get("content") or ""
            if not text or len(text.strip()) < 15:
                continue
            src_id = p.get("source_id") or p.get("evidence_id") or "unknown_src"
            url = p.get("source_url") or p.get("url") or ""
            pub = p.get("publisher_host") or p.get("publisher") or "Unknown Publisher"
            pub_date = p.get("published_at")
            full_body = p.get("full_content") or p.get("body")

            link = self.evaluate_passage(
                claim=claim,
                passage_text=text,
                source_id=src_id,
                source_url=url,
                publisher=pub,
                full_source_text=full_body,
                published_at=pub_date,
                primary_source=p.get("primary_source") is True,
            )
            if link.stance != StanceType.IRRELEVANT:
                links.append(link)

        return links

    def _analyze_stance(
        self,
        claim: AtomicClaim,
        passage: str,
        publisher: str,
        published_at: Optional[str],
        source_url: str = "",
    ) -> Tuple[StanceType, float, bool, bool, str]:
        """Deterministic stance extraction with corporate denial isolation."""
        lower_pass = passage.lower()
        lower_claim = claim.normalized_proposition.lower()
        entity_lower = claim.target_entity.lower()
        from types import SimpleNamespace
        from backend.services.research.proposition_grounding import relation
        alignment, _ = relation(claim.normalized_proposition, claim.target_entity, SimpleNamespace(
            canonical_url=source_url, retrieval_status="SUCCESS", source_role="SECONDARY",
            selection_decision="ACCEPTED", content_depth="FULL_TEXT", relevant_excerpt=passage,
            content=passage, snippet=passage, title="", metadata={}, published_at=published_at))
        # Confirmation vocabulary elsewhere in a document cannot verify a different proposition.
        aligned = alignment in {"SUPPORT", "CONTRADICT", "OUTDATED"}

        # Check entity presence
        has_entity = entity_lower in lower_pass or any(t in lower_pass for t in entity_lower.split() if len(t) > 3)
        if not has_entity:
            return StanceType.IRRELEVANT, 0.2, False, True, "Entity not mentioned in passage."

        # Check corporate denial patterns
        is_denial = any(re.search(pat, lower_pass, re.I) for pat in DENIAL_PATTERNS)
        from backend.services.claim_intelligence.claim_extractor import PREDICATE_PATTERNS
        same_action = any(label == claim.predicate and re.search(pattern, passage, re.I)
                          for pattern, label in PREDICATE_PATTERNS)
        
        # Check temporal match
        temporal_match = alignment != "OUTDATED"
        if claim.temporal_scope in {"today", "yesterday", "this week"} and same_action:
            from datetime import datetime, timezone
            years = [int(value) for value in re.findall(r"\b((?:19|20)\d{2})\b", passage)]
            if years and max(years) < datetime.now(timezone.utc).year:
                temporal_match = False

        # 1. Authoritative / Independent Contradiction vs. Corporate Denial Detection
        is_authority = _is_non_issuer_authority(publisher, source_url)
        has_contradiction = any(re.search(pat, lower_pass, re.I) for pat in CONTRADICTION_PATTERNS)

        if is_authority and (has_contradiction or is_denial) and (alignment == "CONTRADICT" or same_action):
            rationale = (
                f"Authoritative or independent record from {publisher} explicitly refutes or confirms "
                "non-occurrence of the claimed event."
            )
            return StanceType.CONTRADICTS, 0.90, False, temporal_match, rationale

        # Corporate Denial Detection (only for non-regulatory / issuer statements)
        if is_denial and (alignment == "CONTRADICT" or same_action):
            # Denials refute the assertion's certainty, but are evidence of a denial
            rationale = (
                f"Passage records an explicit corporate denial or refutation by {publisher}. "
                "Recorded as evidence of denial, not automatic proof of falsity."
            )
            return StanceType.CONTRADICTS, 0.85, True, temporal_match, rationale

        # 2. Objective Contradiction Detection
        if has_contradiction and alignment == "CONTRADICT":
            rationale = "Passage explicitly refutes, debunks, or contradicts the claimed assertion."
            return StanceType.CONTRADICTS, 0.90, False, temporal_match, rationale

        # 3. Confirmation / Support Detection
        has_confirm = any(re.search(pat, lower_pass, re.I) for pat in CONFIRMATION_PATTERNS)
        predicate_matched = bool(claim.predicate and (claim.predicate in lower_pass or claim.predicate.rstrip("ed") in lower_pass))

        if aligned and (has_confirm or predicate_matched):
            if not temporal_match:
                rationale = (
                    f"Passage confirms a historical {claim.predicate or 'event'}, but does not match "
                    f"the asserted temporal window ('{claim.temporal_scope}'). Potential misleading context."
                )
                return StanceType.MENTIONS, 0.70, False, False, rationale
            elif alignment == "SUPPORT":
                rationale = "Passage provides affirmative documentation confirming the core proposition."
                return StanceType.SUPPORTS, 0.88, False, True, rationale

        # 4. Standard Mention / Relevant Observation
        if any(word in lower_pass for word in lower_claim.split() if len(word) > 4):
            if not temporal_match:
                rationale = (
                    f"Passage discusses the subject matter but references historical events rather than "
                    f"asserted '{claim.temporal_scope}'. Potential misleading context."
                )
            else:
                rationale = "Passage discusses the subject matter but neither definitively verifies nor refutes the core assertion."
            return StanceType.MENTIONS, 0.60, False, temporal_match, rationale

        return StanceType.IRRELEVANT, 0.3, False, True, "Passage content is topical but not evidentiary towards claim."

    def _calculate_offsets(self, passage: str, full_text: Optional[str]) -> Tuple[int, int]:
        """Find character start and end index of passage in full document."""
        if not full_text or not passage:
            return (0, len(passage))
        idx = full_text.find(passage)
        if idx != -1:
            return (idx, idx + len(passage))
        return (-1, -1)


stance_analyzer = StanceAnalyzer()
