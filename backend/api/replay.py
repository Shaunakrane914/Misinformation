"""
Aegis Protocol — Research Replay & Dossier API Router
======================================================
Exposes endpoints for forensic provenance inspection, immutable research dossiers (R-2026-XXXX),
and deterministic investigation replay.
"""

import logging
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend.api.security import require_response_operator
from backend.services.research.replay_ledger import replay_ledger

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/research/replay", tags=["Research Provenance & Replay"])
alias_router = APIRouter(prefix="/api/replay", tags=["Research Provenance & Replay (Alias)"])


@router.get("/dossiers", summary="List Recent Research Dossiers (Operator Only)")
def list_recent_dossiers(
    limit: int = Query(15, ge=1, le=50),
    _operator: None = Depends(require_response_operator),
):
    """List recently completed investigations with immutable session IDs."""
    try:
        dossiers = replay_ledger.list_recent_dossiers(limit=limit)
        return {
            "status": "success",
            "count": len(dossiers),
            "dossiers": dossiers,
        }
    except Exception as e:
        logger.error(f"[API] Failed listing dossiers: {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail="Failed to list research dossiers")


@router.get("/dossiers/{session_id}", summary="Get Full Research Dossier")
def get_research_dossier(session_id: str):
    """Retrieve complete evidence hashes, decision ledger, and lineage DAG for a research ID."""
    clean_id = session_id.strip()
    dossier = replay_ledger.get_dossier(clean_id)
    if not dossier:
        raise HTTPException(status_code=404, detail=f"Research dossier '{clean_id}' not found.")
    return {
        "status": "success",
        "dossier": dossier,
    }


@router.post("/reexecute/{session_id}", summary="Replay Investigation Trace")
@router.get("/reexecute/{session_id}", summary="Replay Investigation Trace (Read-Only GET)", include_in_schema=False)
def replay_investigation(
    request: Request,
    session_id: str,
    mode: str = Query("trace_playback", description="Replay mode: 'trace_playback' or 'refetch_verification'"),
):
    """
    Reruns the playback of an investigation.
    'trace_playback' verifies structural and hash integrity from the ledger.
    'refetch_verification' re-fetches source URLs live to check for content drift (POST only).
    """
    if request.method.upper() == "GET" and mode == "refetch_verification":
        raise HTTPException(
            status_code=405,
            detail="Live refetch_verification is not allowed on GET; use POST.",
            headers={"Allow": "POST"},
        )
    clean_id = session_id.strip()
    replay_res = replay_ledger.replay_investigation(clean_id, mode=mode)
    if replay_res.get("status") == "error":
        raise HTTPException(status_code=404, detail=replay_res.get("error"))
    return replay_res


alias_router.add_api_route("/dossiers", list_recent_dossiers, methods=["GET"], include_in_schema=False)
alias_router.add_api_route("/dossiers/{session_id}", get_research_dossier, methods=["GET"], include_in_schema=False)
alias_router.add_api_route("/reexecute/{session_id}", replay_investigation, methods=["POST", "GET"], include_in_schema=False)
