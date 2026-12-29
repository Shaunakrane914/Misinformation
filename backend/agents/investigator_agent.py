"""
Aegis Protocol — Investigator Agent (Verdict Synthesis & Forensic Chain)
========================================================================
Synthesizes cross-platform evidence and deep research findings into structured,
source-grounded forensic verdicts and auditable evidence chains matching:
- True
- False
- Misleading
- Partially True
- Unverified
- Insufficient Evidence
"""

import inspect
import json
import logging
from typing import Any, Dict, List, Optional

from backend.schemas.agent_outputs import InvestigatorVerdictOutput
from backend.schemas.claim_schemas import SeverityLevel, VerdictType
from backend.services.gemini_service import gemini_service
from backend.services.research import ConfidenceLevel

logger = logging.getLogger(__name__)


class InvestigatorAgent:
    """
    Forensic investigator agent responsible for analyzing cross-platform evidence,
    resolving conflicting claims, calibrating confidence levels, and constructing
    transparent evidence chains: Finding -> Primary Evidence -> Corroboration -> Contradictions.
    """

    def __init__(self):
        logger.info("[InvestigatorAgent] Initialized with calibrated forensic evidence chains and centralized GeminiService")

    def _call_gemini(self, prompt: str, *, purpose: str = "claim_stance_nli") -> str:
        """Compatibility wrapper routing through centralized GeminiService."""
        fn = gemini_service.generate_text
        try:
            sig = inspect.signature(fn)
            accepts_purpose = "purpose" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            )
        except (TypeError, ValueError):
            accepts_purpose = False
        if accepts_purpose:
            return fn(prompt, purpose=purpose, max_output_tokens=512)
        return fn(prompt)

    def _call_gemini_structured(self, prompt: str, *, purpose: str = "claim_stance_nli") -> str:
        """Use DefaultLLMGateway.generate_structured() with Pydantic v2 InvestigatorVerdictOutput."""
        from backend.services.gemini_service import GeminiService

        custom_call = type(self)._call_gemini is not InvestigatorAgent._call_gemini or "_call_gemini" in self.__dict__
        bound_func = getattr(gemini_service.generate_text, "__func__", None)
        patched_service = bound_func is not GeminiService.generate_text

        if not custom_call and not patched_service and hasattr(gemini_service, "gateway"):
            structured = gemini_service.gateway.generate_structured(
                prompt,
                InvestigatorVerdictOutput,
                purpose=purpose,
                max_output_tokens=512,
            )
            return json.dumps(structured.to_verdict_dict())

        return self._call_gemini(prompt, purpose=purpose)

    def determine_verdict(self, claim_text: str, evidence_json: Dict[str, Any]) -> str:
        """
        Synthesize final verdict using evidence context, primary documentation,
        independent corroboration, and explicit contradiction checks.
        """
        sup = evidence_json.get("supporting_evidence", [])
        ref = evidence_json.get("refuting_evidence", [])
        primary_ev = evidence_json.get("primary_evidence", [])
        disagrees = evidence_json.get("what_disagrees", [])
        unknowns = evidence_json.get("what_is_unknown", [])
        contradictions = evidence_json.get("contradictions", [])

        # Handle explicit insufficient evidence or unavailable synthesis edge case
        if evidence_json.get("status") == "SYNTHESIS_UNAVAILABLE" or (not sup and not ref and not primary_ev):
            unavail = evidence_json.get("status") == "SYNTHESIS_UNAVAILABLE"
            return json.dumps({
                "verdict": "Insufficient Evidence",
                "confidence": None,
                "confidence_level": ConfidenceLevel.INSUFFICIENT.value,
                "severity": "Low",
                "synthesis_status": "SYNTHESIS_UNAVAILABLE" if unavail else "NO_EVIDENCE",
                "reasoning": (
                    "Automated stance synthesis was unavailable; retrieved sources require direct human inspection."
                    if unavail else
                    "No verifiable supporting or refuting evidence was supplied for a verdict."
                ),
                "explanation": (
                    "External LLM synthesis could not run; Aegis fails closed rather than guessing a factual verdict."
                    if unavail else
                    "This run did not supply inspectable records; it cannot establish whether relevant records exist elsewhere."
                ),
                "evidence_limitations": [
                    "Automated verdict synthesis unavailable (fail-closed)"
                    if unavail else
                    "No inspectable source documentation supplied"
                ],
                "evidence_chain": {
                    "what_happened": "Not established by this run",
                    "who_says": [],
                    "primary_evidence": [],
                    "independent_corroboration": [],
                    "contradicting_evidence": [],
                    "what_remains_unresolved": ["Whether the claim is supported or refuted by external records"]
                }
            })

        prompt = f"""You are a principal forensic misinformation fact-checking investigator.
Analyze the following claim and structured evidence to determine a definitive truth verdict and construct an evidence chain.

CLAIM:
"{claim_text}"

PRIMARY DOCUMENTATION / OFFICIAL EVIDENCE:
{json.dumps(primary_ev, indent=2)}

GATHERED SUPPORTING EVIDENCE:
{json.dumps(sup, indent=2)}

GATHERED REFUTING EVIDENCE:
{json.dumps(ref, indent=2)}

CONTRADICTIONS & DISAGREEMENTS:
{json.dumps(disagrees or contradictions, indent=2)}

UNRESOLVED GAPS:
{json.dumps(unknowns, indent=2)}

TAXONOMY:
- "True": Fully substantiated by reliable empirical sources, primary documents, or scientific consensus.
- "False": Conclusively contradicted by primary records, official data, or empirical consensus.
- "Misleading": Contains factual fragments but reaches deceptive or false conclusions.
- "Partially True": Core statement is partially accurate, but omits essential context.
- "Unverified": Contradictory evidence exists without definitive resolution.
- "Insufficient Evidence": Lack of credible verifiable sources to make a determination.

CONFIDENCE CALIBRATION:
- "HIGH": Substantiated by verified primary documents or multiple independent source families.
- "MEDIUM": Supported by reliable secondary reporting without unresolvable contradiction.
- "LOW": Relying on single unconfirmed reports, commentary, or conflicting signals.
- "INSUFFICIENT": Lacks verifiable empirical foundation.

TASK:
Respond in STRICT JSON matching this schema:
{{
  "verdict": "True" | "False" | "Misleading" | "Partially True" | "Unverified" | "Insufficient Evidence",
  "confidence": 0.0 to 1.0,
  "confidence_level": "HIGH" | "MEDIUM" | "LOW" | "INSUFFICIENT",
  "severity": "Low" | "Medium" | "High" | "Critical",
  "reasoning": "One concise sentence summarizing the core finding.",
  "explanation": "Detailed multi-sentence explanation breaking down the evidence and why this verdict was reached.",
  "evidence_limitations": ["Limitation 1", "Limitation 2"],
  "evidence_chain": {{
    "what_happened": "Summary of actual observed event or lack thereof",
    "primary_evidence": ["List of official filings, statements, or primary records"],
    "independent_corroboration": ["Summary of independent source groups confirming"],
    "contradicting_evidence": ["Summary of disputes, denials, or conflicting attribution"],
    "what_remains_unresolved": ["Specific missing records or open questions"]
  }}
}}"""

        try:
            return self._call_gemini_structured(prompt, purpose="claim_stance_nli")
        except Exception as e_llm:
            # Fail closed on LLM unavailability: infrastructure/policy failures
            # must NEVER be promoted into TRUE (88%) or Misleading (65%) verdicts.
            logger.info(f"[InvestigatorAgent] LLM reasoning unavailable; failing closed: {e_llm}")
            has_sup = bool(sup)
            has_ref = bool(ref or disagrees or contradictions)
            verdict = "Unverified" if (has_sup and has_ref) else "Insufficient Evidence"
            reasoning = (
                "Conflicting sources were retrieved, but automated stance adjudication is unavailable; direct review required."
                if (has_sup and has_ref) else
                "Automated verdict synthesis is unavailable; retrieved records require direct inspection before concluding."
            )
            return json.dumps({
                "verdict": verdict,
                "confidence": None,
                "confidence_level": ConfidenceLevel.INSUFFICIENT.value,
                "severity": "Low",
                "synthesis_status": "SYNTHESIS_UNAVAILABLE",
                "reasoning": reasoning,
                "explanation": (
                    f"Fail-closed abstention: LLM synthesis failed while reviewing {len(sup)} supporting "
                    f"and {len(ref)} refuting candidate records."
                ),
                "evidence_limitations": [
                    "Automated LLM verdict synthesis unavailable; no factual verdict certified."
                ],
                "evidence_chain": {
                    "what_happened": "Not certified (automated synthesis unavailable)",
                    "primary_evidence": primary_ev[:3],
                    "independent_corroboration": sup[:3],
                    "contradicting_evidence": (ref or disagrees or contradictions)[:3],
                    "what_remains_unresolved": (unknowns or ["Direct review of retrieved passages required"])[:3],
                }
            })

    def extract_verdict(self, raw_text: str) -> Dict[str, Any]:
        """Parse raw model output into validated verdict dictionary."""
        fallback = {
            "verdict": "Insufficient Evidence",
            "confidence": None,
            "confidence_level": ConfidenceLevel.INSUFFICIENT.value,
            "severity": "Low",
            "reasoning": "Verdict synthesis did not return a valid response; no conclusion can be drawn.",
            "explanation": "The model response could not be parsed; retrieved-source conclusions are unavailable.",
            "evidence_limitations": ["Automated verdict synthesis fallback engaged"],
            "evidence_chain": {
                "what_happened": "Not established",
                "primary_evidence": [],
                "independent_corroboration": [],
                "contradicting_evidence": [],
                "what_remains_unresolved": ["Verification could not be completed"]
            }
        }

        if not raw_text:
            return fallback

        try:
            cleaned = raw_text.strip()
            if cleaned.startswith("```json"):
                cleaned = cleaned.split("```json")[1].split("```")[0].strip()
            elif cleaned.startswith("```"):
                cleaned = cleaned.split("```")[1].split("```")[0].strip()

            data = json.loads(cleaned)
            return InvestigatorVerdictOutput.model_validate(data).to_verdict_dict()
        except Exception as e:
            logger.warning(f"[InvestigatorAgent] Verdict extraction failed: {e}")
            return fallback

    def process(self, claim_text: str, evidence_json: Dict[str, Any]) -> Dict[str, Any]:
        """Full pipeline execution for investigator agent."""
        raw_text = self.determine_verdict(claim_text, evidence_json)
        result = self.extract_verdict(raw_text)
        response = gemini_service.gateway.last_response
        if response is not None and result.get("confidence") is not None:
            result["llm_provenance"] = {
                "provider": response.provider,
                "model": response.model,
                "synthetic": response.synthetic,
                "evidence_eligible": not response.synthetic,
            }
        return result

    def investigate(self, claim_text: str, evidence_list: Optional[List[Any]] = None) -> Dict[str, Any]:
        """Convenience evaluation method for batch/eval benchmarks."""
        if isinstance(evidence_list, dict):
            evidence_json = evidence_list
        else:
            evidence_json = {
                "supporting_evidence": [e for e in (evidence_list or []) if getattr(e, "evidence_type", "") == "supporting"],
                "refuting_evidence": [e for e in (evidence_list or []) if getattr(e, "evidence_type", "") == "refuting"],
                "overall_evidence_confidence": 0.5
            }
        return self.process(claim_text, evidence_json)


_investigator_singleton: Optional[InvestigatorAgent] = None


def get_investigator_agent() -> InvestigatorAgent:
    """Return singleton instance of InvestigatorAgent."""
    global _investigator_singleton
    if _investigator_singleton is None:
        _investigator_singleton = InvestigatorAgent()
    return _investigator_singleton
