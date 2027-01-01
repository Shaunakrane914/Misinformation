"""
Aegis Protocol — API Router Registry
====================================
Exposes modular domain routers for FastAPI application assembly.
"""

from fastapi import APIRouter
from backend.api.system import router as system_router
from backend.api.claims import router as claims_router
from backend.api.agent_reach import router as agent_reach_router
from backend.api.threat_lab import router as threat_lab_router
from backend.api.agents import router as agents_router
from backend.api.replay import router as replay_router, alias_router as replay_alias_router

from backend.api.research_jobs import router as research_jobs_router

all_routers = [
    research_jobs_router,
    system_router,
    claims_router,
    agent_reach_router,
    threat_lab_router,
    agents_router,
    replay_router,
    replay_alias_router,
]

# Optional monitoring is not part of the normal acquisition runtime. Importing
# its module creates persistent storage, so do not even initialize it without
# explicit operator configuration. No Huginn access is needed for the agents.
import os
if os.environ.get("HUGINN_ENABLED", "").lower() == "true" and os.environ.get("HUGINN_WEBHOOK_SECRET", "").strip():
    from backend.api.events import router as events_router
    all_routers.append(events_router)
