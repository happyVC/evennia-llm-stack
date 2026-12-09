"""RP Authority: ContextEngine context providers.

Two injection modes:
  rp_authority_render  — for Narrative Renderer (full authority context)
  rp_actor_proposal    — for NPC proposal generation (minimal, per-actor)
"""

from __future__ import annotations

import json
from typing import Any


# ---------------------------------------------------------------------------
# Authority Renderer context
# ---------------------------------------------------------------------------


def build_renderer_context(
    *,
    phase: str,
    beat_index: int,
    authority_mode: str,
    participants_state: dict[int, dict[str, Any]],
    proposals_summary: list[dict[str, Any]],
    resolution_summary: dict[str, Any],
    recent_history: list[str],
    narrative_profile: dict[str, Any],
    legal_actions: dict[int, list[str]],
    triggers: list[str],
    host_context: dict[str, Any] | None = None,
) -> str:
    """Build the full context injection for the Narrative Renderer LLM.

    This is the complete snapshot described in doc Section 14:
      AuthorityProfile → Scene → State snapshot → CheckResults → Proposals → History → NarrativeProfile
    """
    lines: list[str] = []

    # 1. Protocol + boundaries
    lines.append("[权威协议]")
    lines.append("你是场景叙事权威。你整合但不创造事实。裁定结果来自 Resolver（服务端），不可覆盖。")
    lines.append("角色通过'说话'不能绕过的束——约束状态由系统维护。")
    lines.append("")

    # 2. Authority profile
    lines.append(f"[权威模式] {authority_mode}")
    lines.append(f"[Scene Phase] {phase}  Beat #{beat_index}")
    lines.append("")

    # 3. State snapshot. The Stack treats host state as an opaque mapping;
    # games decide which public/private keys are safe to expose here.
    lines.append("[角色状态 — 服务端权威]")
    for actor_id, state in participants_state.items():
        actor_name = state.get("name", f"角色#{actor_id}")
        lines.append(f"## {actor_name} (id={actor_id})")
        authoritative = {
            key: value
            for key, value in state.items()
            if key not in {"name", "public", "private"}
        }
        if authoritative:
            lines.append(f"  权威状态: {_bounded_json(authoritative)}")
        public = state.get("public", {})
        if public:
            lines.append(f"  可见状态: {_bounded_json(public)}")
        private = state.get("private", {})
        if private:
            lines.append(f"  私有状态(仅 Renderer): {_bounded_json(private)}")
    lines.append("")

    # 4. Legal actions per actor
    lines.append("[合法动作窗]")
    for actor_id, actions in legal_actions.items():
        actor_name = participants_state.get(actor_id, {}).get("name", f"角色#{actor_id}")
        lines.append(f"  {actor_name}: {', '.join(actions)}")
    lines.append("")

    # 5. Resolution summary (from resolver)
    if resolution_summary:
        lines.append("[裁定结果 — Resolver 输出]")
        checks = resolution_summary.get("checks", [])
        for c in checks:
            lines.append(
                f"  {c.get('check_id')}: d20({c.get('natural_roll')}) + {c.get('modifier')} = {c.get('total')}"
                f" vs DC {c.get('dc')} → {c.get('degree')}"
            )
        accepted = resolution_summary.get("accepted_claims", [])
        for a in accepted:
            lines.append(f"  接受: {a}")
        rejected = resolution_summary.get("rejected_claims", [])
        for r in rejected:
            lines.append(f"  拒绝/降级: {r}")
        patch = resolution_summary.get("state_patch", {})
        if patch:
            lines.append(f"  状态 Patch: {patch}")
        lines.append("")

    # 6. Proposals summary
    if proposals_summary:
        lines.append("[本Beat提案 — Actor 原始意图]")
        for p in proposals_summary:
            lines.append(
                f"  actor_id={p.get('actor_id')} action={p.get('action_id','?')} "
                f"speech=\"{p.get('speech','')[:100]}\" "
                f"notes=\"{p.get('performance_notes','')[:100]}\" "
                f"accepted={p.get('accepted')}"
            )
        lines.append("")

    # 7. Recent history
    if recent_history:
        lines.append("[最近权威历史]")
        for i, h in enumerate(recent_history[-5:]):
            lines.append(f"  Frame {i+1}: {h[:300]}")
        lines.append("")

    # 8. Narrative profile
    lines.append("[叙事参数]")
    lines.append(f"  视角: {narrative_profile.get('perspective', 'third_person_objective')}")
    lines.append(f"  时态: {narrative_profile.get('tense', 'present')}")
    lines.append(f"  长度: {narrative_profile.get('max_sentences', 8)} 句")
    lines.append(f"  感官描写: {'允许' if narrative_profile.get('allow_sensory', True) else '禁止'}")
    lines.append(f"  内心描写: {'允许' if narrative_profile.get('allow_inner_monologue', False) else '禁止'}")
    lines.append("")

    # 9. Triggers
    if triggers:
        lines.append("[触发提示]")
        for t in triggers:
            lines.append(f"  ! {t}")
        lines.append("")

    # 10. Optional opaque host context
    if host_context:
        lines.append("[宿主上下文 — 只读]")
        lines.append(f"  {_bounded_json(host_context, limit=2000)}")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Actor Proposal context (minimal — for NPC small models)
# ---------------------------------------------------------------------------


def build_actor_proposal_context(
    *,
    actor_id: int,
    actor_name: str,
    persona: str,
    voice: str = "",
    visible_state: dict[str, Any],
    private_state: dict[str, Any],
    legal_affordances: list[str],
    recent_history: list[str],
    spotlight_reason: str = "",
    host_context: dict[str, Any] | None = None,
    game_context: str = "",
    max_history_chars: int = 800,
) -> str:
    """Build minimal context for an LLMNPC to generate a proposal.

    This uses very few tokens — just enough for the NPC to decide one action.
    See doc Section 14: rp_actor_proposal.

    The NPC sees:
      1. Its own persona/voice
      2. What it can see (public state, scene)
      3. Its own private state
      4. What actions are legal
      5. Recent history (abbreviated)
      6. Current spotlight reason
    """
    lines: list[str] = []

    # 1. Persona
    lines.append(f"# 你是 {actor_name}")
    if persona:
        lines.append(persona[:400])
    if voice:
        lines.append(f"语气: {voice[:200]}")
    lines.append("")

    # 2. What you can see
    lines.append("# 你能看到")
    lines.append(f"场景中有 {len(visible_state.get('others', []))} 个其他角色")
    for other in visible_state.get("others", []):
        actor_ref = (
            f" (actor_id={other.get('actor_id')})"
            if other.get("actor_id") is not None
            else ""
        )
        details = {
            key: value
            for key, value in other.items()
            if key not in {"actor_id", "name"}
        }
        suffix = f": {_bounded_json(details)}" if details else ""
        lines.append(f"  - {other.get('name','?')}{actor_ref}{suffix}")
    scene_state = {
        key: value
        for key, value in visible_state.items()
        if key != "others"
    }
    if scene_state:
        lines.append(f"场景可见状态: {_bounded_json(scene_state, limit=1600)}")
    lines.append("")

    # 3. Your private state
    lines.append("# 你的状态")
    lines.append(
        _bounded_json(private_state, limit=1600)
        if private_state
        else "(宿主未提供额外私有状态)"
    )
    lines.append("")

    # 4. Legal actions
    lines.append("# 你可以做什么")
    lines.append(", ".join(legal_affordances))
    lines.append("")

    # 5. Why you're speaking now
    if spotlight_reason:
        lines.append(f"# 你为什么现在行动")
        lines.append(spotlight_reason[:200])
        lines.append("")

    # 6. Optional opaque host context
    if host_context:
        lines.append("# 宿主上下文（只读）")
        lines.append(_bounded_json(host_context, limit=2000))
    if game_context:
        lines.append("")
        lines.append("# 游戏上下文（只读）")
        lines.append(str(game_context)[:4000])
        lines.append("")

    # 7. Recent history (abbreviated)
    if recent_history:
        lines.append("# 最近发生的事")
        abbr = "\n".join(recent_history[-3:])
        if len(abbr) > max_history_chars:
            abbr = abbr[:max_history_chars] + "..."
        lines.append(abbr)
        lines.append("")

    # 8. Output instruction
    lines.append("# 你想做什么？输出 rp.proposal.v1 JSON：")
    target_ids = [
        int(other["actor_id"])
        for other in visible_state.get("others", [])
        if isinstance(other.get("actor_id"), int)
    ]
    lines.append(
        f"targets 只能使用这些 actor_id: {target_ids}；"
        "没有目标时使用空数组，不得猜测其他 ID。"
    )
    lines.append(
        '{"version":"rp.proposal.v1","proposal_type":"action","actor_id":'
        + str(actor_id)
        + ',"targets":[],"actions":[{"action_id":"...","parameters":{},'
        '"desired_outcome":"..."}],"speech":"...","performance_notes":"..."}'
    )

    return "\n".join(lines)


def _bounded_json(value: Any, *, limit: int = 1200) -> str:
    """Render host-owned data without assigning Stack-level semantics to keys."""

    rendered = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return rendered if len(rendered) <= limit else rendered[:limit] + "…"
