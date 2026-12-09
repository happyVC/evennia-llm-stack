"""RP Authority: Pacing Director (LLM-driven).

The Pacing Director decides rhythm, spotlight, and phase — not facts or dice.
"""

from __future__ import annotations

import json as _json
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class PacingDecision:
    spotlights: list[int] = field(default_factory=list)
    silence_budget: int = 0
    participant_budget: int = 2
    narrative_density: str = "medium"
    unresolved_threads: list[str] = field(default_factory=list)
    tension: float = 0.0
    phase_should_advance: bool = False
    next_phase: str = ""
    beat_locked: bool = False


PACING_SYSTEM_PROMPT = """你是 RP 节奏导演。你的职责只限于以下范围：

1. 决定本轮哪些 NPC 值得响应（spotlight）
2. 为每个活跃 NPC 分配一次表达机会
3. 判断叙述密度：low(1-2句) / medium(3-5句) / high(6-10句)
4. 判断场景 phase 是否应当推进
5. 判断当前 Beat 是否应该锁定并进入裁定

你不能：
- 产生骰点、状态 patch、新事实
- 决定角色成功或失败
- 替角色说话
- 改变世界状态

输出严格 JSON：
{
  "spotlights": [actor_id, ...],
  "silence_budget": 0,
  "participant_budget": 2,
  "narrative_density": "medium",
  "unresolved_threads": [],
  "tension": 0.0,
  "phase_should_advance": false,
  "next_phase": "",
  "beat_locked": false
}"""


def build_pacing_prompt(
    phase: str,
    beat_index: int,
    participants: list[dict[str, Any]],
    recent_history: str,
    pending_proposals: int,
    unresolved: list[str],
) -> str:
    lines = [
        f"当前 Scene Phase: {phase}",
        f"Beat 编号: {beat_index}",
        f"待裁定提案数: {pending_proposals}",
    ]
    if unresolved:
        lines.append(f"未解决线索: {', '.join(unresolved)}")
    lines.append("")
    lines.append("参与者状态:")
    for p in participants:
        lines.append(
            f"  actor_id={p['actor_id']} controller={p['controller']} "
            f"last_beat={p.get('last_spoke_beat', -1)} "
            f"capabilities={p.get('capabilities', [])}"
        )
    lines.append("")
    lines.append("最近权威历史（精简）:")
    lines.append(recent_history or "(无)")
    lines.append("")
    lines.append("请输出 PacingDecision JSON。")
    return "\n".join(lines)


def parse_pacing(content: str) -> PacingDecision:
    data = _safe_json(content)
    return PacingDecision(
        spotlights=_int_list(data.get("spotlights")),
        silence_budget=int(data.get("silence_budget", 0)),
        participant_budget=int(data.get("participant_budget", 2)),
        narrative_density=str(data.get("narrative_density", "medium")),
        unresolved_threads=_str_list(data.get("unresolved_threads")),
        tension=float(data.get("tension", 0.0)),
        phase_should_advance=bool(data.get("phase_should_advance", False)),
        next_phase=str(data.get("next_phase", "")),
        beat_locked=bool(data.get("beat_locked", False)),
    )


def _safe_json(content: str) -> dict[str, Any]:
    content = (content or "").strip()
    import re
    m = re.search(r"\{[\s\S]*\}", content)
    text = m.group(0) if m else content
    try:
        return _json.loads(text)
    except _json.JSONDecodeError:
        return {}


def _int_list(value: Any) -> list[int]:
    if not isinstance(value, list):
        return []
    return [int(v) for v in value if isinstance(v, (int, float))]


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(v) for v in value]
