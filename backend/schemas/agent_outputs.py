"""Strict Pydantic v2 structured output schemas for Aegis LLM agents.

Used with `DefaultLLMGateway.generate_structured()` so ResearchAgent and
InvestigatorAgent validate structured model responses natively with fail-closed
fallback behavior instead of brittle ad-hoc JSON slicing.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.schemas.claim_schemas import SeverityLevel, VerdictType
from backend.services.research.research_models import ConfidenceLevel


def _coerce_str_list(value: Any) -> List[str]:
    if not isinstance(value, list):
        return []
    return [str(v).strip() for v in value if v is not None and str(v).strip()]


def _coerce_evidence_entries(value: Any) -> List[Union[str, Dict[str, Any]]]:
    if not isinstance(value, list):
        return []
    out: List[Union[str, Dict[str, Any]]] = []
    for entry in value:
        if isinstance(entry, dict):
            out.append(entry)
        elif entry is not None and str(entry).strip():
            out.append(str(entry).strip())
    return out


class ResearchSynthesisOutput(BaseModel):
    """Pydantic v2 structured output contract for ResearchAgent synthesis."""

    model_config = ConfigDict(extra="allow")

    what_we_know: List[str] = Field(default_factory=list)
    what_sources_say: List[str] = Field(default_factory=list)
    primary_evidence: List[str] = Field(default_factory=list)
    what_disagrees: List[str] = Field(default_factory=list)
    what_is_unknown: List[str] = Field(default_factory=list)
    supporting_evidence: List[Union[str, Dict[str, Any]]] = Field(default_factory=list)
    refuting_evidence: List[Union[str, Dict[str, Any]]] = Field(default_factory=list)
    overall_evidence_confidence: Optional[float] = Field(default=0.0)
    sources_analyzed: List[str] = Field(default_factory=list)

    @field_validator(
        "what_we_know",
        "what_sources_say",
        "primary_evidence",
        "what_disagrees",
        "what_is_unknown",
        "sources_analyzed",
        mode="before",
    )
    @classmethod
    def _validate_str_lists(cls, value: Any) -> List[str]:
        return _coerce_str_list(value)

    @field_validator("supporting_evidence", "refuting_evidence", mode="before")
    @classmethod
    def _validate_evidence_lists(cls, value: Any) -> List[Union[str, Dict[str, Any]]]:
        return _coerce_evidence_entries(value)

    @field_validator("overall_evidence_confidence", mode="before")
    @classmethod
    def _validate_confidence(cls, value: Any) -> Optional[float]:
        if value is None:
            return None
        try:
            num = float(value)
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, min(1.0, num))


class EvidenceChainOutput(BaseModel):
    """Structured forensic evidence chain attached to a verdict."""

    model_config = ConfigDict(extra="allow")

    what_happened: str = "Not established"
    primary_evidence: List[Any] = Field(default_factory=list)
    independent_corroboration: List[Any] = Field(default_factory=list)
    contradicting_evidence: List[Any] = Field(default_factory=list)
    what_remains_unresolved: List[Any] = Field(default_factory=list)


class InvestigatorVerdictOutput(BaseModel):
    """Pydantic v2 structured output contract for InvestigatorAgent verdicts."""

    model_config = ConfigDict(extra="allow")

    verdict: str = VerdictType.UNVERIFIED.value
    confidence: Optional[float] = None
    confidence_level: Optional[str] = None
    severity: str = SeverityLevel.MEDIUM.value
    reasoning: str = "Evidence review complete."
    explanation: Optional[str] = None
    evidence_limitations: List[str] = Field(default_factory=list)
    evidence_chain: EvidenceChainOutput = Field(default_factory=EvidenceChainOutput)

    @field_validator("verdict", mode="before")
    @classmethod
    def _normalize_verdict(cls, value: Any) -> str:
        raw = str(value or "Unverified").strip()
        valid = {v.value.lower(): v.value for v in VerdictType}
        return valid.get(raw.lower(), VerdictType.UNVERIFIED.value)

    @field_validator("confidence", mode="before")
    @classmethod
    def _normalize_confidence(cls, value: Any) -> Optional[float]:
        if value is None:
            return None
        num = float(value)
        return max(0.0, min(1.0, num))

    @field_validator("severity", mode="before")
    @classmethod
    def _normalize_severity(cls, value: Any) -> str:
        raw = str(value or "Medium").strip().capitalize()
        valid = {s.value for s in SeverityLevel}
        return raw if raw in valid else SeverityLevel.MEDIUM.value

    @field_validator("evidence_limitations", mode="before")
    @classmethod
    def _normalize_limitations(cls, value: Any) -> List[str]:
        return _coerce_str_list(value)

    def to_verdict_dict(self) -> Dict[str, Any]:
        conf = self.confidence
        valid_levels = {c.value for c in ConfidenceLevel}
        raw_lvl = str(self.confidence_level or "").upper()
        if raw_lvl in valid_levels:
            conf_level = raw_lvl
        elif conf is None:
            conf_level = ConfidenceLevel.INSUFFICIENT.value
        elif conf >= 0.80:
            conf_level = ConfidenceLevel.HIGH.value
        elif conf >= 0.50:
            conf_level = ConfidenceLevel.MEDIUM.value
        else:
            conf_level = ConfidenceLevel.LOW.value

        out: Dict[str, Any] = {
            "verdict": self.verdict,
            "confidence": conf,
            "confidence_score": conf,
            "confidence_level": conf_level,
            "severity": self.severity,
            "reasoning": self.reasoning,
            "explanation": self.explanation if self.explanation is not None else self.reasoning,
            "evidence_limitations": list(self.evidence_limitations),
            "evidence_chain": self.evidence_chain.model_dump(),
        }
        extras = self.model_extra or {}
        if "_aegis_provenance" in extras:
            out["llm_provenance"] = extras["_aegis_provenance"]
        return out
