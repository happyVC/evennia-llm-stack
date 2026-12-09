from __future__ import annotations

from .client import OpenAICompatibleClient
from .protocol import (
    ALLOWED_INTENTS,
    DECISION_TEMPLATE,
    RP_DECISION_TEMPLATE,
    LLMAgentDecision,
    parse_decision,
    sanitize_model_output,
)


class LLMDecisionFormatter:
    """Registry-routed second-stage decision normalizer."""

    client_cls = OpenAICompatibleClient

    def __init__(self, client=None):
        self.client = client or self.client_cls()

    @property
    def enabled(self) -> bool:
        return True

    def describe(self) -> str:
        return "decision.repair registry purpose"

    def format(
        self,
        *,
        original_prompt: str,
        invalid_content: str,
        parse_error: str,
        allowed_intents: list[str] | tuple[str, ...],
        require_rp: bool = False,
        resolved_config=None,
    ):
        if resolved_config is None:
            raise RuntimeError("decision.repair requires a resolved registry configuration.")
        prompt = _formatter_prompt(
            original_prompt=original_prompt,
            invalid_content=invalid_content,
            parse_error=parse_error,
            allowed_intents=allowed_intents,
            require_rp=require_rp,
        )
        request = self.client.complete_resolved(
            resolved_config,
            prompt,
            system="Normalize one LLMNPC decision into compact schema-valid JSON only.",
        )
        request.addCallback(
            lambda content: parse_decision(
                content,
                allowed_intents=allowed_intents,
                require_rp=require_rp,
            )
        )
        return request


def _formatter_prompt(
    *,
    original_prompt: str,
    invalid_content: str,
    parse_error: str,
    allowed_intents: list[str] | tuple[str, ...],
    require_rp: bool = False,
) -> str:
    allowed = ", ".join(intent for intent in allowed_intents if intent in ALLOWED_INTENTS)
    candidate = sanitize_model_output(invalid_content)
    if candidate:
        task = (
            "Preserve the candidate's intended action while converting it to the protocol.\n"
            f"Candidate final output:\n{candidate}"
        )
    else:
        task = (
            "The primary model produced no final answer. Choose one legal decision from the original request.\n"
            f"Original decision request:\n{original_prompt}"
        )
    template = RP_DECISION_TEMPLATE if require_rp else DECISION_TEMPLATE
    protocol_rule = (
        "Use rp.decision.v1 and omit rp_patch unless a short-lived scene-direction change is necessary."
        if require_rp
        else "say and sayto are immediate messages. Never claim that state changed directly."
    )
    return (
        "Return exactly one compact JSON object and no commentary.\n"
        f"Allowed intents: {allowed}.\n"
        f"Template: {template}\n"
        f"{protocol_rule}\n"
        f"Primary error: {parse_error}\n\n"
        f"{task}"
    )
