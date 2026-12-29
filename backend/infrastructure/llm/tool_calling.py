"""Bounded structured tool-calling engine with Pydantic validation & deterministic fallback.

Provides an auditable, bounded multi-turn tool-execution loop built on top of
`DefaultLLMGateway.generate_structured()`:
- Every tool declares a strict Pydantic v2 `input_schema`.
- Every turn is validated via `ToolTurnDirective` (`action="tool_call"` or `"final_answer"`).
- Hard budgets (`max_turns`, `max_tool_calls`) prevent unbounded loops or runaway API spend.
- Deterministic fallback handler guarantees safe fail-closed termination if the gateway
  fails, returns invalid JSON, selects an unknown tool, or exhausts its turn budget.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Type

from pydantic import BaseModel, Field, ValidationError

from backend.infrastructure.llm.gateway import DefaultLLMGateway, get_llm_gateway

logger = logging.getLogger(__name__)


class ToolTurnDirective(BaseModel):
    """Structured turn response expected from the LLM gateway."""

    action: Literal["tool_call", "final_answer"]
    tool_name: Optional[str] = None
    arguments: Dict[str, Any] = Field(default_factory=dict)
    final_answer: Optional[Any] = None
    rationale: str = ""


class ToolCallTrace(BaseModel):
    """Single audited tool invocation record."""

    turn: int
    tool_name: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    valid_args: bool
    status: Literal["success", "rejected", "error"]
    output: Optional[Any] = None
    error: Optional[str] = None


class BoundedToolExecutionResult(BaseModel):
    """Complete result & audit trace of a bounded tool-calling run."""

    status: Literal["completed", "fallback"]
    stopped_reason: str
    turns_used: int
    max_turns: int
    tool_calls: List[ToolCallTrace] = Field(default_factory=list)
    final_answer: Any = None
    fallback_used: bool = False


@dataclass(frozen=True)
class ToolSpec:
    """Declarative specification for a callable tool with a Pydantic v2 input schema."""

    name: str
    description: str
    input_schema: Type[BaseModel]
    handler: Callable[[BaseModel], Any]

    def schema_summary(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.input_schema.model_json_schema(),
        }


class BoundedToolRunner:
    """Executes bounded, schema-validated tool-calling loops with fail-closed fallback."""

    HARD_MAX_TURNS = 8

    def __init__(
        self,
        tools: Sequence[ToolSpec],
        *,
        gateway: Optional[DefaultLLMGateway] = None,
        max_turns: int = 4,
        max_tool_calls: int = 4,
    ) -> None:
        if max_turns < 1 or max_turns > self.HARD_MAX_TURNS:
            raise ValueError(f"max_turns must be between 1 and {self.HARD_MAX_TURNS}")
        if max_tool_calls < 0 or max_tool_calls > self.HARD_MAX_TURNS:
            raise ValueError(f"max_tool_calls must be between 0 and {self.HARD_MAX_TURNS}")
        self._tools: Dict[str, ToolSpec] = {t.name: t for t in tools}
        self._gateway = gateway or get_llm_gateway()
        self.max_turns = max_turns
        self.max_tool_calls = max_tool_calls

    @property
    def tool_schemas(self) -> List[Dict[str, Any]]:
        return [spec.schema_summary() for spec in self._tools.values()]

    def _build_turn_prompt(
        self,
        task_prompt: str,
        history: List[ToolCallTrace],
        turn: int,
    ) -> str:
        tools_json = json.dumps(self.tool_schemas, indent=2)
        history_json = json.dumps([h.model_dump() for h in history], indent=2)
        return (
            f"TASK:\n{task_prompt}\n\n"
            f"AVAILABLE TOOLS (strict JSON schemas):\n{tools_json}\n\n"
            f"TURN: {turn}/{self.max_turns} (tool calls used: {len(history)}/{self.max_tool_calls})\n"
            f"PREVIOUS TOOL OBSERVATIONS:\n{history_json}\n\n"
            "Respond ONLY in strict JSON matching:\n"
            '{"action": "tool_call" | "final_answer", "tool_name": str|null, '
            '"arguments": object, "final_answer": any, "rationale": str}'
        )

    def run(
        self,
        task_prompt: str,
        *,
        deterministic_fallback: Callable[[List[ToolCallTrace], str], Any],
        purpose: str = "claim_synthesis",
        model: Optional[str] = None,
    ) -> BoundedToolExecutionResult:
        traces: List[ToolCallTrace] = []
        calls_executed = 0

        for turn in range(1, self.max_turns + 1):
            prompt = self._build_turn_prompt(task_prompt, traces, turn)
            try:
                directive = self._gateway.generate_structured(
                    prompt,
                    ToolTurnDirective,
                    model=model,
                    purpose=purpose,
                    max_output_tokens=512,
                )
            except Exception as exc:
                reason = f"GATEWAY_OR_SCHEMA_ERROR:{type(exc).__name__}"
                logger.info("[BoundedToolRunner] Failing over to deterministic fallback (%s)", reason)
                return BoundedToolExecutionResult(
                    status="fallback",
                    stopped_reason=reason,
                    turns_used=turn,
                    max_turns=self.max_turns,
                    tool_calls=traces,
                    final_answer=deterministic_fallback(traces, reason),
                    fallback_used=True,
                )

            if directive.action == "final_answer":
                return BoundedToolExecutionResult(
                    status="completed",
                    stopped_reason="FINAL_ANSWER",
                    turns_used=turn,
                    max_turns=self.max_turns,
                    tool_calls=traces,
                    final_answer=directive.final_answer,
                    fallback_used=False,
                )

            # Action == "tool_call"
            if calls_executed >= self.max_tool_calls:
                reason = "MAX_TOOL_CALLS_EXCEEDED"
                return BoundedToolExecutionResult(
                    status="fallback",
                    stopped_reason=reason,
                    turns_used=turn,
                    max_turns=self.max_turns,
                    tool_calls=traces,
                    final_answer=deterministic_fallback(traces, reason),
                    fallback_used=True,
                )

            tool_name = str(directive.tool_name or "").strip()
            spec = self._tools.get(tool_name)
            if spec is None:
                traces.append(
                    ToolCallTrace(
                        turn=turn,
                        tool_name=tool_name or "<missing>",
                        arguments=dict(directive.arguments or {}),
                        valid_args=False,
                        status="rejected",
                        error=f"Unknown tool '{tool_name}'",
                    )
                )
                continue

            try:
                validated_args = spec.input_schema.model_validate(directive.arguments or {})
            except ValidationError as exc:
                traces.append(
                    ToolCallTrace(
                        turn=turn,
                        tool_name=tool_name,
                        arguments=dict(directive.arguments or {}),
                        valid_args=False,
                        status="rejected",
                        error=f"Schema validation failed: {exc.errors()[0].get('msg', 'invalid input')}",
                    )
                )
                continue

            calls_executed += 1
            try:
                output = spec.handler(validated_args)
                traces.append(
                    ToolCallTrace(
                        turn=turn,
                        tool_name=tool_name,
                        arguments=validated_args.model_dump(),
                        valid_args=True,
                        status="success",
                        output=output,
                    )
                )
            except Exception as exc:
                traces.append(
                    ToolCallTrace(
                        turn=turn,
                        tool_name=tool_name,
                        arguments=validated_args.model_dump(),
                        valid_args=True,
                        status="error",
                        error=f"{type(exc).__name__}: {exc}",
                    )
                )

        reason = "MAX_TURNS_EXHAUSTED"
        return BoundedToolExecutionResult(
            status="fallback",
            stopped_reason=reason,
            turns_used=self.max_turns,
            max_turns=self.max_turns,
            tool_calls=traces,
            final_answer=deterministic_fallback(traces, reason),
            fallback_used=True,
        )
