"""Retrieve exact, qualified passages for claim synthesis."""

import hashlib
import logging
import math
import re
import time
from collections import Counter
from functools import lru_cache
from itertools import zip_longest
from threading import Lock

import numpy as np

from backend.services.research.evidence_advisor import private_or_secret_text
from backend.services.research.passage_extractor import has_usable_passage
from backend.services.research.passage_records import captured_passages
from backend.services.research.source_registry import source_registry

logger = logging.getLogger(__name__)
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
RERANKER_NAME = "cross-encoder/ms-marco-MiniLM-L6-v2"
MAX_CANDIDATES = 48
CASCADE_CANDIDATES = 128
RERANK_CANDIDATES = 24
WINDOW_CHARS = 1000
MAX_PASSAGE_CHARS = 1800
MAX_CONTEXT_CHARS = 8000
MAX_SOURCES = 8
_model_slot = Lock()


_TERMS_RE = re.compile(r"[^\W_]+")
_SENT_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")


def _terms(text):
    return Counter(_TERMS_RE.findall(text.casefold()))


def _bm25(query, texts):
    documents = [_terms(text) for text in texts]
    query_terms = _terms(query)
    lengths = [sum(doc.values()) for doc in documents]
    count = len(documents)
    average_length = sum(lengths) / count or 1
    frequency = Counter(term for doc in documents for term in doc if term in query_terms)
    weights = {
        term: math.log1p((count - hits + 0.5) / (hits + 0.5))
        for term, hits in frequency.items()
    }
    scores = []
    for doc, length in zip(documents, lengths):
        norm = 1.2 * (0.25 + 0.75 * length / average_length)
        scores.append(sum(weight * (2.2 * doc[term]) / (doc[term] + norm) for term, weight in weights.items()))
    return scores


@lru_cache(maxsize=1)
def _load_encoder():
    try:
        from sentence_transformers import SentenceTransformer

        return SentenceTransformer(
            MODEL_NAME, device="cpu", local_files_only=True, trust_remote_code=False,
            model_kwargs={"use_safetensors": True},
        )
    except Exception as error:
        logger.info("Passage embedding model unavailable (%s)", type(error).__name__)
        return None


def _dense_scores(query, texts):
    if not _model_slot.acquire(blocking=False):
        return None
    try:
        model = _load_encoder()
        if model is None:
            return None
        vectors = model.encode([query, *texts], batch_size=16, normalize_embeddings=True,
                               convert_to_numpy=True, show_progress_bar=False)
        scores = vectors[1:] @ vectors[0]
        if scores.shape == (len(texts),) and np.isfinite(scores).all():
            try:
                from backend.services.research.drift_monitor import embedding_drift_monitor
                embedding_drift_monitor.record_embedding(vectors[0])
            except Exception:
                pass
            return scores
    except Exception as error:
        logger.info("Passage embedding failed (%s)", type(error).__name__)
    finally:
        _model_slot.release()
    return None


@lru_cache(maxsize=1)
def _load_cross_encoder():
    try:
        from sentence_transformers import CrossEncoder

        return CrossEncoder(RERANKER_NAME, device="cpu", max_length=512,
                            local_files_only=True, trust_remote_code=False,
                            model_kwargs={"use_safetensors": True})
    except Exception as error:
        logger.info("Passage cross-encoder unavailable (%s)", type(error).__name__)
        return None


def _cross_scores(query, texts):
    if not _model_slot.acquire(blocking=False):
        return None
    try:
        model = _load_cross_encoder()
        if model is None:
            return None
        scores = np.asarray(model.predict([(query, text) for text in texts], batch_size=8,
                                         show_progress_bar=False))
        if scores.shape == (len(texts),) and np.isfinite(scores).all():
            return scores
    except Exception as error:
        logger.info("Passage cross-encoder failed (%s)", type(error).__name__)
    finally:
        _model_slot.release()
    return None


def _sentence_windows(text):
    start = None
    end = 0
    boundaries = list(_SENT_BOUNDARY_RE.finditer(text))
    spans = zip([0, *(match.end() for match in boundaries)],
                [*(match.start() for match in boundaries), len(text)])
    for left, right in spans:
        if start is not None and right - start > WINDOW_CHARS:
            yield start, end
            start = None
        if right - left <= WINDOW_CHARS:
            start = left if start is None else start
            end = right
    if start is not None:
        yield start, end


def _passage_windows(passage):
    """Keep adjacent sentences together. Every window is a slice of the capture."""
    text = passage["text"]
    if len(text) <= WINDOW_CHARS:
        yield passage
        return
    for start, end in _sentence_windows(text):
        digest = hashlib.sha256(f'{passage["passage_id"]}:{start}:{end}'.encode()).hexdigest()[:16]
        yield {**passage, "passage_id": "ps_" + digest, "parent_passage_id": passage["passage_id"],
               "start": passage["start"] + start, "end": passage["start"] + end, "text": text[start:end]}


def _eligible_passages(items, query, *, full_capture=False):
    sources = []
    for item in items:
        meta = item.metadata
        if item.is_authenticated or not has_usable_passage(item):
            continue
        if meta.get("temporal_required") and not meta.get("temporal_eligible"):
            continue
        if not source_registry.model_decision(item.canonical_url, meta.get("page_metadata"))["eligible"]:
            continue
        passages = []
        records = (captured_passages(item, "fact_check", query, limit=None) if full_capture
                   else meta.get("passages", []))
        windows = (window for passage in records for window in _passage_windows(passage)) if full_capture else records
        for passage in windows:
            text, start, end = passage["text"], passage["start"], passage["end"]
            if (
                passage["evidence_id"] != item.id
                or passage["relevance"] not in {"DIRECTLY_RELEVANT", "CONTEXTUAL"}
                or not 0 <= start < end <= len(item.content or "")
                or len(text) > MAX_PASSAGE_CHARS
                or (item.content or "")[start:end] != text
                or not has_usable_passage({"content": text, "content_depth": item.content_depth})
                or private_or_secret_text(text)
            ):
                continue
            passages.append({**passage, "source_url": item.canonical_url})
        if passages:
            sources.append(sorted(passages, key=lambda row: row["relevance"] != "DIRECTLY_RELEVANT"))
    # Admit candidates across sources before filling the model's batch budget.
    ordered = [passage for batch in zip_longest(*sources) for passage in batch if passage is not None]
    if not full_capture or len(ordered) <= CASCADE_CANDIDATES:
        return ordered if full_capture else ordered[:MAX_CANDIDATES]
    # Keep query anchors anywhere in the capture and sample the rest across
    # document positions so dense retrieval can still surface paraphrases.
    scores = _bm25(query[:1800], [passage["text"] for passage in ordered])
    anchors = [i for i in sorted(range(len(ordered)), key=lambda i: -scores[i]) if scores[i] > 0]
    anchors = set(anchors[:CASCADE_CANDIDATES // 2])
    others = [i for i in range(len(ordered)) if i not in anchors]
    sample = np.linspace(0, len(others) - 1, CASCADE_CANDIDATES - len(anchors), dtype=int)
    admitted = anchors | {others[i] for i in sample}
    return [ordered[i] for i in sorted(admitted)]


def rank_passage_texts(query, texts, mode):
    """Rank an already cleared text pool. Also used by the offline evaluator."""
    if not texts:
        return [], {}
    _t0 = time.perf_counter()
    query = query[:1800]
    lexical = _bm25(query, texts)
    lexical_order = [i for i in sorted(range(len(texts)), key=lambda i: -lexical[i]) if lexical[i] > 0]
    order = lexical_order
    trace = {"method": "bm25"}
    if mode == "lexical":
        try:
            from backend.infrastructure.worker_pool_lru import metrics_collector
            metrics_collector.observe_retrieval("lexical", time.perf_counter() - _t0)
        except Exception:
            pass
        return order, trace

    dense = _dense_scores(query, texts)
    if dense is None:
        trace["fallback"] = "DENSE_UNAVAILABLE_OR_BUSY"
    else:
        dense_order = sorted(range(len(texts)), key=lambda i: -dense[i])
        if mode == "hybrid":
            fusion = Counter({i: 1 / (60 + rank) for rank, i in enumerate(order, 1)})
            for rank, i in enumerate(dense_order, 1):
                fusion[i] += 1 / (60 + rank)
            order = sorted(fusion, key=fusion.get, reverse=True)
            trace["method"] = "bm25_dense_rrf"
        else:
            order = dense_order
            trace["method"] = "dense"
        trace["embedding_model"] = MODEL_NAME

    if mode == "cascade" and order:
        # Exact names and identifiers can rescue a relevant window that the
        # embedding model placed just outside its shortlist.
        shortlist = order[:RERANK_CANDIDATES - 6]
        shortlist += [i for i in lexical_order if i not in shortlist][:6]
        shortlist += [i for i in order if i not in shortlist][:RERANK_CANDIDATES - len(shortlist)]
        cross = _cross_scores(query, [texts[i] for i in shortlist])
        if cross is None:
            trace["reranker_fallback"] = "CROSS_ENCODER_UNAVAILABLE_OR_BUSY"
        else:
            reranked = [shortlist[i] for i in sorted(range(len(shortlist)), key=lambda i: -cross[i])]
            order = reranked + [i for i in order if i not in shortlist]
            trace.update(method=trace["method"] + "_cross_encoder", reranker_model=RERANKER_NAME,
                         reranked_passages=len(shortlist))
    try:
        from backend.infrastructure.worker_pool_lru import metrics_collector
        metrics_collector.observe_retrieval(str(trace.get("method") or mode), time.perf_counter() - _t0)
    except Exception:
        pass
    return order, trace


def retrieve_claim_passages(query, items, mode):
    """Retrieve exact, approved passages and preserve their original citation offsets."""
    trace = {"requested_mode": mode, "method": None, "eligible_passages": 0, "selected_passage_ids": []}
    if private_or_secret_text(query):
        return [], dict(trace, status="SKIPPED_PRIVACY")

    passages = _eligible_passages(items, query, full_capture=mode == "cascade")
    trace["eligible_passages"] = len(passages)
    if not passages:
        return [], dict(trace, status="NO_ELIGIBLE_PASSAGES")

    order, ranking_trace = rank_passage_texts(query, [passage["text"] for passage in passages], mode)
    trace.update(ranking_trace)

    selected, seen_sources = [], set()
    remaining = MAX_CONTEXT_CHARS
    for index in order:
        passage = passages[index]
        source = passage["source_url"] or passage["evidence_id"]
        if source in seen_sources or len(passage["text"]) > remaining:
            continue
        selected.append(passage)
        seen_sources.add(source)
        remaining -= len(passage["text"])
        if len(selected) == MAX_SOURCES:
            break
    trace["selected_passage_ids"] = [passage["passage_id"] for passage in selected]
    return selected, dict(trace, status="SELECTED" if selected else "NO_MATCH")
