"""RP Authority narrative rendering.

The renderer verbalizes already committed facts. It never writes state.
"""

from __future__ import annotations

import json as _json
import re
from dataclasses import dataclass, field
from typing import Any

from .types import (
    AuthorityProfile,
    CheckDegree,
    CheckResult,
    NarrativeProfile,
    RPProposalIntent,
    ResolutionOutcome,
    RuntimeStateSnapshot,
)


@dataclass(frozen=True, slots=True)
class AuthorityEmission:
    history_text: str
    included_proposal_ids: list[int] = field(default_factory=list)
    fact_refs: list[str] = field(default_factory=list)
    state_revision: int = 0
    next_focus_actor_ids: list[int] = field(default_factory=list)
    rendered_by: str = ""
    state_patch: list[dict[str, Any]] = field(default_factory=list)


def parse_emission(content: str) -> dict[str, Any]:
    """Parse the bounded renderer protocol and reject unknown write fields."""

    raw = str(content or "").strip()
    match = re.search(r"\{[\s\S]*\}", raw)
    data = _json.loads(match.group(0) if match else raw)
    if not isinstance(data, dict):
        raise ValueError("renderer response must be a JSON object")
    if data.get("version") != "rp.authority.emission.v1":
        raise ValueError("unsupported renderer response version")
    if "state_patch" in data:
        raise ValueError("renderer response must not contain state_patch")
    allowed = {
        "version",
        "history_text",
        "included_proposal_ids",
        "fact_refs",
        "next_focus_actor_ids",
    }
    if set(data) - allowed:
        raise ValueError("renderer response contains unknown fields")
    history_text = str(data.get("history_text") or "").strip()
    if not history_text:
        raise ValueError("renderer response requires history_text")
    return {
        "history_text": history_text,
        "included_proposal_ids": _int_values(data.get("included_proposal_ids")),
        "fact_refs": _str_values(data.get("fact_refs")),
        "next_focus_actor_ids": _int_values(data.get("next_focus_actor_ids")),
    }


def emission_schema() -> dict[str, Any]:
    """Strict structured-output schema for the read-only renderer."""

    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "version": {
                "type": "string",
                "enum": ["rp.authority.emission.v1"],
            },
            "history_text": {"type": "string", "minLength": 1, "maxLength": 8000},
            "included_proposal_ids": {
                "type": "array",
                "items": {"type": "integer", "minimum": 1},
            },
            "fact_refs": {
                "type": "array",
                "items": {"type": "string", "maxLength": 160},
            },
            "next_focus_actor_ids": {
                "type": "array",
                "items": {"type": "integer", "minimum": 1},
            },
        },
        "required": [
            "version",
            "history_text",
            "included_proposal_ids",
            "fact_refs",
            "next_focus_actor_ids",
        ],
    }


# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------


RENDERER_SYSTEM_PROMPT = """你是场景叙事权威。你的唯一职责是把服务器已经裁定并提交的事实，整合为统一的第三人称客观叙事。

核心守则：
1. 你输出的叙事是游戏世界的客观事实，不是某一角色的讲述
2. 当角色意图被约束状态否决时，描写尝试与失败，不输出"他做不到"
3. 保留角色原文对话（如有），但可压缩
4. 每帧通常 3-5 句中文
5. 禁止对玩家使用第二人称
6. 任何角色不能通过"说话"绕过物理约束——约束由系统数据维护
7. 不要声称未发生的事实、不被允许的状态变化、不存在的结果
8. 可引用已接受的提案中的表演细节
9. 你不得提出、输出或暗示新的状态补丁；状态已经由服务器提交

玩家代理权边界：
- 玩家意图（逃跑、反抗等）保留，只裁定结果
- 玩家对白语义保留
- 玩家内心由玩家自己，NERATOR 不能替玩家创造感受
- NPC 内心只能按 NarrativeProfile 配置决定

输出格式：
{
  "version": "rp.authority.emission.v1",
  "history_text": "...统一第三人称叙事...",
  "included_proposal_ids": [...],
  "fact_refs": [...],
  "next_focus_actor_ids": [...]
}"""


# ---------------------------------------------------------------------------
# Renderer prompt builder
# ---------------------------------------------------------------------------


def build_renderer_prompt(
    phase: str,
    beat_index: int,
    outcomes: ResolutionOutcome,
    proposals: list[dict[str, Any]],
    snapshots_before: dict[int, RuntimeStateSnapshot],
    snapshots_after: dict[int, RuntimeStateSnapshot],
    detailed_states: dict[int, dict[str, Any]] | None = None,
    profiles: dict[int, dict[str, Any]] | None = None,
    narrative_profile: NarrativeProfile | None = None,
    recent_emissions: list[str] | None = None,
    authority_profile: AuthorityProfile | None = None,
) -> str:
    profiles = profiles or {}
    narrative_profile = narrative_profile or NarrativeProfile()
    recent_emissions = recent_emissions or []

    lines: list[str] = []
    lines.append(f"Scene Phase: {phase} | Beat: {beat_index}")
    if authority_profile:
        lines.append(f"Authority Mode: {authority_profile.authority_mode.value}")
    lines.append("")

    lines.append("== 已完成裁定 ==")
    for result in outcomes.results:
        lines.append(
            f"  {result.check_id}: d20({result.natural_roll}) + {result.modifier} = {result.total} "
            f"vs DC {result.dc} → {result.degree.value}"
        )
    for claim in outcomes.accepted_claims:
        lines.append(f"  接受: {_json.dumps(claim, ensure_ascii=False)}")
    for claim in outcomes.rejected_claims:
        lines.append(f"  拒绝: {_json.dumps(claim, ensure_ascii=False)}")
    if outcomes.state_patch:
        lines.append(f"  Resolver State Patch: {_json.dumps(outcomes.state_patch, ensure_ascii=False)}")
    lines.append("")

    lines.append("== 演员提案 ==")
    for p in proposals:
        lines.append(
            f"  proposal_id={p.get('id')} actor_id={p.get('actor_id')} "
            f"type={p.get('proposal_type')} "
            f"action={p.get('action_id','')} "
            f"speech=\"{p.get('speech','')[:120]}\" "
            f"notes=\"{p.get('performance_notes','')[:120]}\""
        )
    proposal_ids = [
        int(proposal["id"])
        for proposal in proposals
        if isinstance(proposal.get("id"), int)
    ]
    lines.append(
        f"  included_proposal_ids 只能使用: {proposal_ids}；"
        "不得猜测或生成其他 ID。"
    )
    lines.append("")

    # Host state is opaque to the Stack; it is context, not a write schema.
    if detailed_states:
        lines.append("== 宿主提供的角色详细状态（只读） ==")
        for actor_id, state in detailed_states.items():
            lines.append(
                f"  actor_id={actor_id}: "
                f"{_json.dumps(state, ensure_ascii=False, default=str)[:1600]}"
            )
        lines.append("")

    lines.append("== 状态差异 (Resolver 已提交) ==")
    for actor_id in snapshots_before:
        before = snapshots_before.get(actor_id)
        after = snapshots_after.get(actor_id)
        if before and after:
            changes = _diff_snapshot(before, after)
            if changes:
                lines.append(f"  actor_id={actor_id}: {', '.join(changes)}")
    if not any(_diff_snapshot(before, after) for _, before in snapshots_before.items() if (after := snapshots_after.get(_))):
        lines.append("  (无 Resolver 差异)")
    lines.append("")

    lines.append("== 叙事参数 ==")
    lines.append(f"  perspective={narrative_profile.perspective}")
    lines.append(f"  tense={narrative_profile.tense}")
    lines.append(f"  max_sentences={narrative_profile.max_sentences}")
    lines.append(f"  allow_sensory={narrative_profile.allow_sensory}")
    lines.append(f"  allow_inner={narrative_profile.allow_inner_monologue}")
    if authority_profile:
        lines.append(f"  show_dice={authority_profile.dice_visibility}")
    lines.append("")

    if recent_emissions:
        lines.append("== 最近历史 ==")
        for i, emission in enumerate(recent_emissions[-3:]):
            lines.append(f"  [Frame -{len(recent_emissions) - i}] {emission[:300]}")
        lines.append("")

    lines.append("请输出 rp.authority.emission.v1 JSON。不得包含 state_patch。")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Deterministic fallback renderer
# ---------------------------------------------------------------------------


def fallback_render(
    outcomes: ResolutionOutcome,
    proposals: list[dict[str, Any]],
    profile: NarrativeProfile,
) -> AuthorityEmission:
    """Template-based rendering when LLM is unavailable."""
    parts: list[str] = []
    included_ids: list[int] = []

    for p in proposals:
        pid = p.get("id")
        if pid is not None:
            included_ids.append(int(pid))

        speech = p.get("speech", "")
        action_id = p.get("action_id", "")
        actor_name = p.get("actor_name", f"角色#{p.get('actor_id', '?')}")

        result_info = ""
        for r in outcomes.results:
            result_info = f" (判定: d20={r.natural_roll}, {r.degree.value})"

        if speech and action_id == "speech.say":
            parts.append(f"{actor_name}说：\"{speech}\"")
        elif p.get("proposal_type") == "reaction" and p.get("accepted") is False:
            parts.append(f"{actor_name}尝试{p.get('desired_outcome', action_id)}但失败了{result_info}")
        elif p.get("accepted") is False:
            parts.append(f"{actor_name}尝试{action_id}但未成功{result_info}")
        else:
            parts.append(f"{actor_name}执行了{action_id}{result_info}")

    history_text = "\n".join(parts) if parts else "场景继续。"

    if profile.show_dice and outcomes.results:
        dice_lines = ["--- [判定明细] ---"]
        for r in outcomes.results:
            dice_lines.append(
                f"{r.check_id}: d20({r.natural_roll}) + {r.modifier} = {r.total} "
                f"vs DC {r.dc} → {r.degree.value}"
            )
        history_text += "\n" + "\n".join(dice_lines)

    return AuthorityEmission(
        history_text=history_text,
        included_proposal_ids=included_ids,
        fact_refs=[],
        next_focus_actor_ids=[],
        rendered_by="fallback",
        state_patch=[],
    )


# ---------------------------------------------------------------------------
# Emission validator
# ---------------------------------------------------------------------------


def validate_emission(
    emission: AuthorityEmission,
    outcomes: ResolutionOutcome,
    snapshots: dict[int, RuntimeStateSnapshot],
    *,
    allowed_proposal_ids: set[int] | None = None,
) -> list[str]:
    """Post-render checks. Returns list of violations."""
    violations: list[str] = []
    text = emission.history_text

    if not str(text or "").strip():
        violations.append("empty_history_text")
    if emission.state_patch:
        violations.append("renderer_state_patch_forbidden")
    if len(emission.included_proposal_ids) != len(set(emission.included_proposal_ids)):
        violations.append("duplicate_included_proposal_ids")
    if allowed_proposal_ids is not None and any(
        proposal_id not in allowed_proposal_ids
        for proposal_id in emission.included_proposal_ids
    ):
        violations.append("unknown_included_proposal_id")
    if any(actor_id not in snapshots for actor_id in emission.next_focus_actor_ids):
        violations.append("unknown_next_focus_actor_id")

    return violations


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _diff_snapshot(before: RuntimeStateSnapshot, after: RuntimeStateSnapshot) -> list[str]:
    changes = []
    for field in ("posture", "mobility", "stamina"):
        bv = getattr(before, field, None)
        av = getattr(after, field, None)
        if bv != av:
            changes.append(f"{field}: {bv} → {av}")
    before_cond = set(before.conditions)
    after_cond = set(after.conditions)
    added = after_cond - before_cond
    removed = before_cond - after_cond
    if added:
        changes.append(f"+{added}")
    if removed:
        changes.append(f"-{removed}")
    return changes


def _int_values(value: Any) -> list[int]:
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        if isinstance(item, bool):
            continue
        try:
            normalized = int(item)
        except (TypeError, ValueError):
            continue
        if normalized > 0 and normalized not in result:
            result.append(normalized)
    return result


def _str_values(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        normalized = str(item or "").strip()
        if normalized and normalized not in result:
            result.append(normalized[:160])
    return result
