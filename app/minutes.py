"""Speaker-turn chunking, per-chunk extraction, and merge/dedupe for visit minutes.

The extractor is a deterministic offline stub standing in for the model gateway
(S5-GW).  Every stage keeps the same JSON schema so that a real model call can
replace ``extract_chunk`` without touching the merge step.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any

DEFAULT_CHUNK_CHARS = 6000
DEFAULT_OVERLAP = 2

# Deterministic keyword dictionary used by the offline stub.  A production
# deployment swaps this for the S5-GW prompt; the output schema stays identical.
NEED_WORDS = {
    "工位": "workstation",
    "独立办公室": "private_office",
    "会议室": "meeting_room",
    "注册地址": "registered_address",
    "活动场地": "event",
    "会员服务": "membership",
}


@dataclass(frozen=True)
class Turn:
    seq: int
    speaker: str
    text: str


def chunk_limit() -> int:
    """Read SAI_MINUTES_CHUNK_CHARS, falling back to the documented default.

    A malformed or non-positive value must not crash a request or produce
    empty chunking, so it degrades to 6000.
    """
    raw = os.environ.get("SAI_MINUTES_CHUNK_CHARS", "")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_CHUNK_CHARS
    return value if value > 0 else DEFAULT_CHUNK_CHARS


def _carry(current: list[Turn], overlap: int, limit: int) -> list[Turn]:
    """Last <=overlap turns of a block, but never a tail that alone exceeds the limit."""
    carried: list[Turn] = []
    total = 0
    for turn in reversed(current):
        if len(carried) >= overlap or total + len(turn.text) > limit:
            break
        carried.insert(0, turn)
        total += len(turn.text)
    return carried


def chunk_turns(
    turns: list[Turn], max_chars: int | None = None, overlap: int = DEFAULT_OVERLAP
) -> list[list[Turn]]:
    """Split turns into blocks of at most ``max_chars`` characters.

    Blocks break on speaker-turn boundaries and share the last ``overlap``
    turns with the next block.  An individual turn longer than the limit is
    unavoidable and becomes a block on its own.
    """
    limit = max_chars or chunk_limit()
    overlap = max(0, overlap)
    if not turns:
        return []
    if sum(len(t.text) for t in turns) <= limit:
        return [list(turns)]

    chunks: list[list[Turn]] = []
    current: list[Turn] = []
    size = 0
    for turn in turns:
        if current and size + len(turn.text) > limit:
            chunks.append(current)
            current = _carry(current, overlap, limit)
            size = sum(len(t.text) for t in current)
        current.append(turn)
        size += len(turn.text)
    if current:
        if chunks and current == chunks[-1]:
            return chunks
        chunks.append(current)
    return chunks


def _empty() -> dict[str, Any]:
    return {"summary": "", "needs": [], "decision_makers": [], "next_steps": [], "evidence_within_original": True}


def extract_chunk(turns: list[Turn], chunk_index: int = 0, chunk_total: int = 1) -> dict[str, Any]:
    """Extract one chunk.  Output is structurally identical to the final result."""
    result = _empty()
    result["summary"] = f"块 {chunk_index + 1}/{chunk_total}：{len(turns)} 个分段。"
    for turn in turns:
        for word, need_type in NEED_WORDS.items():
            if word in turn.text:
                result["needs"].append(
                    {
                        "need_type": need_type,
                        "description": f"客户提到{word}需求",
                        "evidence_seqs": [turn.seq],
                    }
                )
        if "明天" in turn.text or "下周" in turn.text:
            result["next_steps"].append(
                {"action": "按客户时间发送方案", "owner_side": "我方", "evidence_seqs": [turn.seq]}
            )
        if "负责" in turn.text and "采购" in turn.text:
            result["decision_makers"].append(
                {"person_ref": "P1", "title": "采购负责人", "role": "decision_maker", "evidence_seqs": [turn.seq]}
            )
    return result


def _merge_items(
    partials: list[dict[str, Any]], section: str, key_fields: tuple[str, ...]
) -> list[dict[str, Any]]:
    """Dedupe one section across chunks and union its evidence sequences."""
    merged: list[dict[str, Any]] = []
    index: dict[tuple[str, ...], int] = {}
    for partial in partials:
        for item in partial[section]:
            key = tuple(str(item.get(field, "")) for field in key_fields)
            position = index.get(key)
            if position is None:
                index[key] = len(merged)
                merged.append({**item, "evidence_seqs": list(item["evidence_seqs"])})
                continue
            target = merged[position]
            for seq in item["evidence_seqs"]:
                if seq not in target["evidence_seqs"]:
                    target["evidence_seqs"].append(seq)
    for item in merged:
        item["evidence_seqs"] = sorted(item["evidence_seqs"])
    return merged


def merge_chunks(partials: list[dict[str, Any]], chunk_total: int) -> dict[str, Any]:
    """Merge chunk results: dedupe needs/steps/people and keep original seqs."""
    needs = _merge_items(partials, "needs", ("need_type", "description"))
    steps = _merge_items(partials, "next_steps", ("action", "owner_side"))
    people = _merge_items(partials, "decision_makers", ("person_ref", "title", "role"))
    return {
        "summary": f"共 {chunk_total} 个处理块，合并后 {len(needs)} 项需求、{len(steps)} 项待办、{len(people)} 位决策人。",
        "needs": needs,
        "decision_makers": people,
        "next_steps": steps,
        "evidence_within_original": True,
    }


def extract_minutes(turns: list[Turn]) -> dict[str, Any]:
    chunks = chunk_turns(turns)
    total = len(chunks)
    partials = [extract_chunk(chunk, i, total) for i, chunk in enumerate(chunks)]
    merged = merge_chunks(partials, total)
    valid = {t.seq for t in turns}
    merged["evidence_within_original"] = all(
        seq in valid
        for item in merged["needs"] + merged["next_steps"] + merged["decision_makers"]
        for seq in item["evidence_seqs"]
    )
    return merged


def notes_to_turns(notes: str) -> list[Turn]:
    """Turn handwritten notes into pseudo-turns, one per line/sentence."""
    lines = [line.strip() for line in re.split(r"[\n。；;]", notes) if line.strip()]
    return [Turn(seq=i, speaker="S1", text=line) for i, line in enumerate(lines)]
