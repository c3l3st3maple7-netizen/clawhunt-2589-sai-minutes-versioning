"""Adversarial QA suite for AC1-AC4 and the surrounding contract."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.minutes import Turn, chunk_turns, extract_minutes
from app.queue import REVIEW_QUEUE
from conftest import seed_long_transcript, seed_visit

H = {"X-User-Id": "u-sales"}
BASE = "/api/sai/visits/visit-1/minutes"


def _generate(client: TestClient, body: dict[str, Any], visit: str = "visit-1", **headers: str) -> Any:
    return client.post(f"/api/sai/visits/{visit}/minutes", json=body, headers={**H, **headers})


# ---------------------------------------------------------------- AC1 chunking


def test_20000_char_transcript_is_chunked_and_keeps_original_seqs(client: TestClient) -> None:
    seed_visit()
    recording_id = seed_long_transcript(segments=200, chars=100, seq_start=1000)
    response = _generate(client, {"recording_id": recording_id})
    assert response.status_code == 202, response.text
    latest = client.get(f"{BASE}/latest").json()
    content = latest["content"]
    assert "共 " in content["summary"] and "个处理块" in content["summary"]
    assert "4 个处理块" in content["summary"] or "3 个处理块" in content["summary"], content["summary"]
    seqs = [s for item in content["needs"] + content["next_steps"] + content["decision_makers"] for s in item["evidence_seqs"]]
    assert seqs and all(1000 <= s < 1200 for s in seqs)
    assert content["evidence_within_original"] is True
    # Overlapping blocks must not duplicate a merged need; both keywords dedupe to one each.
    keys = [(n["need_type"], n["description"]) for n in content["needs"]]
    assert len(keys) == len(set(keys)) == 2, keys
    assert all(n["evidence_seqs"] == list(range(1000, 1200)) for n in content["needs"]), content["needs"]


def test_chunking_overlaps_two_turns() -> None:
    turns = [Turn(seq=i, speaker="S1" if i % 2 == 0 else "S2", text="x" * 1500) for i in range(10)]
    chunks = chunk_turns(turns, max_chars=4000, overlap=2)
    assert len(chunks) > 1
    assert chunks[1][0].seq == chunks[0][-2].seq
    # Every turn appears in the output, in original order.
    flattened = [t.seq for chunk in chunks for t in chunk]
    assert set(range(10)) <= set(flattened)


def test_single_chunk_when_under_limit_and_empty_input() -> None:
    turns = [Turn(seq=i, speaker="S1", text="x" * 10) for i in range(3)]
    assert len(chunk_turns(turns, max_chars=6000)) == 1
    assert chunk_turns([], max_chars=10) == []


def test_oversized_single_turn_does_not_loop_or_drop_turns() -> None:
    turns = [Turn(seq=1, speaker="S1", text="y" * 9000), Turn(seq=2, speaker="S2", text="z" * 10)]
    chunks = chunk_turns(turns, max_chars=6000, overlap=2)
    assert [t.seq for chunk in chunks for t in chunk] == [1, 2]


@pytest.mark.parametrize("raw", ["", "abc", "0", "-5"])
def test_malformed_chunk_env_falls_back(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("SAI_MINUTES_CHUNK_CHARS", raw)
    turns = [Turn(seq=i, speaker="S1", text="x" * 3000) for i in range(5)]
    assert len(chunk_turns(turns)) > 1


def test_custom_chunk_env_is_honoured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAI_MINUTES_CHUNK_CHARS", "1000")
    turns = [Turn(seq=i, speaker="S1", text="x" * 600) for i in range(4)]
    assert len(chunk_turns(turns)) > 1
    monkeypatch.setenv("SAI_MINUTES_CHUNK_CHARS", "999999")
    assert len(chunk_turns(turns)) == 1


def test_overlap_duplicates_removed_across_all_sections() -> None:
    turns = [
        Turn(seq=i, speaker="S1", text="下周给方案，采购负责人负责。需要独立办公室。") for i in range(6)
    ]
    content = extract_minutes(turns)
    assert len(content["needs"]) == 1
    assert len(content["next_steps"]) == 1
    assert len(content["decision_makers"]) == 1
    assert content["needs"][0]["evidence_seqs"] == list(range(6))


# ------------------------------------------------------------- AC2 notes bounds


def test_notes_length_bounds(client: TestClient) -> None:
    seed_visit()
    short = _generate(client, {"notes_text": "太短"})
    assert short.status_code == 422 and short.json()["detail"]["code"] == "NOTES_LENGTH"
    below = _generate(client, {"notes_text": "字" * 19})
    assert below.status_code == 422
    exact_min = _generate(client, {"notes_text": "字" * 20})
    assert exact_min.status_code == 202, exact_min.text
    exact_max = _generate(client, {"notes_text": "字" * 5000})
    assert exact_max.status_code == 202, exact_max.text
    above = _generate(client, {"notes_text": "字" * 5001})
    assert above.status_code == 422
    blank = _generate(client, {"notes_text": " " * 30})
    assert blank.status_code == 422
    punctuation = _generate(client, {"notes_text": "。" * 20})
    assert punctuation.status_code == 422 and punctuation.json()["detail"]["code"] == "NOTES_EMPTY"


def test_notes_generation_produces_structured_minutes(client: TestClient) -> None:
    seed_visit()
    notes = "客户需要四十个工位，下周三之前给出正式方案与报价。采购负责人王经理负责对接。"
    assert _generate(client, {"notes_text": notes}).status_code == 202
    content = client.get(f"{BASE}/latest").json()["content"]
    assert content["needs"][0]["need_type"] == "workstation"
    assert content["evidence_within_original"] is True


def test_malformed_json_body_is_422(client: TestClient) -> None:
    seed_visit()
    response = client.post(
        BASE, content=b"{not-json", headers={**H, "Content-Type": "application/json"}
    )
    assert response.status_code == 422


def test_two_sources_or_none_rejected(client: TestClient) -> None:
    seed_visit()
    recording_id = seed_long_transcript(segments=3, chars=40)
    both = _generate(client, {"recording_id": recording_id, "notes_text": "字" * 30})
    assert both.status_code == 422 and both.json()["detail"]["code"] == "ONE_SOURCE_REQUIRED"
    neither = _generate(client, {})
    assert neither.status_code == 422


# ------------------------------------------------------------- AC3 consent 410


def test_revoked_consent_returns_410(client: TestClient) -> None:
    seed_visit(revoked=True)
    recording_id = seed_long_transcript(segments=3, chars=40)
    response = _generate(client, {"recording_id": recording_id})
    assert response.status_code == 410
    assert response.json()["detail"]["code"] == "RECORDING_CONSENT_REVOKED"
    notes = _generate(client, {"notes_text": "客户需要四十个工位，下周三之前给出正式方案与报价。"})
    assert notes.status_code == 410


def test_recording_state_guards(client: TestClient) -> None:
    seed_visit()
    pending = seed_long_transcript(segments=2, chars=40, status="pending")
    assert _generate(client, {"recording_id": pending}).status_code == 409
    not_acked = seed_long_transcript(segments=2, chars=40, consent_status="pending")
    assert _generate(client, {"recording_id": not_acked}).status_code == 409
    empty = seed_long_transcript(segments=0, chars=40)
    response = _generate(client, {"recording_id": empty})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "TRANSCRIPT_EMPTY"


def test_recording_of_other_visit_is_not_found(client: TestClient) -> None:
    seed_visit()
    seed_visit(visit_id="visit-2")
    foreign = seed_long_transcript(visit_id="visit-2", segments=2, chars=40)
    response = _generate(client, {"recording_id": foreign})
    assert response.status_code == 404 and response.json()["detail"]["code"] == "RECORDING_NOT_FOUND"


def test_missing_or_deleted_visit_is_404(client: TestClient) -> None:
    assert _generate(client, {"notes_text": "字" * 30}, visit="nope").status_code == 404
    seed_visit(visit_id="gone", deleted=True)
    assert _generate(client, {"notes_text": "字" * 30}, visit="gone").status_code == 404


# ------------------------------------------------------------- AC4 versions


def test_edit_bumps_version_and_old_version_remains(client: TestClient) -> None:
    seed_visit()
    recording_id = seed_long_transcript(segments=5, chars=40)
    task_id = _generate(client, {"recording_id": recording_id}).json()["task_id"]
    first = client.put(f"{BASE}/{task_id}", json={"content": {"summary": "人工修订版"}}, headers=H)
    assert first.status_code == 200 and first.json()["version"] == 2
    second = client.put(f"{BASE}/{task_id}", json={"content": {"summary": "第二版"}}, headers=H)
    assert second.json()["version"] == 3

    v1 = client.get(f"{BASE}/latest", params={"version": 1}).json()
    assert v1["version"] == 1 and v1["source"] == "ai_generated"
    v2 = client.get(f"{BASE}/latest", params={"version": 2}).json()
    assert v2["version"] == 2 and v2["source"] == "human_edit" and v2["content"]["summary"] == "人工修订版"
    newest = client.get(f"{BASE}/latest").json()
    assert newest["version"] == 3 and newest["source"] == "human_edit"
    assert newest["content"]["summary"] == "第二版"
    assert newest["review_status"] == "confirmed"


def test_edit_validation_and_scope(client: TestClient) -> None:
    seed_visit()
    seed_visit(visit_id="visit-2")
    recording_id = seed_long_transcript(segments=3, chars=40)
    task_id = _generate(client, {"recording_id": recording_id}).json()["task_id"]

    assert client.put(f"{BASE}/{task_id}", json={"content": {}}, headers=H).status_code == 422
    assert client.put(f"{BASE}/unknown", json={"content": {"a": 1}}, headers=H).status_code == 404
    wrong_visit = client.put(
        "/api/sai/visits/visit-2/minutes/" + task_id, json={"content": {"a": 1}}, headers=H
    )
    assert wrong_visit.status_code == 404


def test_latest_errors(client: TestClient) -> None:
    seed_visit()
    assert client.get(f"{BASE}/latest").status_code == 404
    recording_id = seed_long_transcript(segments=2, chars=40)
    _generate(client, {"recording_id": recording_id})
    assert client.get(f"{BASE}/latest", params={"version": 99}).status_code == 404


# --------------------------------------------------------- idempotency/tenancy


def test_same_source_returns_existing_task(client: TestClient) -> None:
    seed_visit()
    recording_id = seed_long_transcript(segments=3, chars=40)
    first = _generate(client, {"recording_id": recording_id}).json()
    second = _generate(client, {"recording_id": recording_id}).json()
    assert second["reused"] is True and second["task_id"] == first["task_id"]
    notes = "客户需要四十个工位，下周三之前给出正式方案与报价。"
    a = _generate(client, {"notes_text": notes}).json()
    b = _generate(client, {"notes_text": notes}).json()
    assert b["reused"] is True and b["task_id"] == a["task_id"] and b["task_id"] != first["task_id"]


def test_different_recording_creates_second_task(client: TestClient) -> None:
    seed_visit()
    one = seed_long_transcript(segments=2, chars=40)
    two = seed_long_transcript(segments=2, chars=40)
    first = _generate(client, {"recording_id": one}).json()
    second = _generate(client, {"recording_id": two}).json()
    assert first["task_id"] != second["task_id"] and second["reused"] is False


def test_concurrent_duplicate_generate_creates_one_task(client: TestClient) -> None:
    seed_visit()
    recording_id = seed_long_transcript(segments=50, chars=100)

    def call() -> dict[str, Any]:
        return TestClient(client.app).post(BASE, json={"recording_id": recording_id}, headers=H).json()

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: call(), range(6)))
    ids = {r["task_id"] for r in results}
    assert len(ids) == 1, results
    rows = client.get(f"{BASE}/latest").json()
    assert rows["version"] == 1 and rows["source"] == "ai_generated"


def test_concurrent_edits_get_distinct_versions(client: TestClient) -> None:
    seed_visit()
    recording_id = seed_long_transcript(segments=3, chars=40)
    task_id = _generate(client, {"recording_id": recording_id}).json()["task_id"]

    def edit(n: int) -> int:
        response = TestClient(client.app).put(
            f"{BASE}/{task_id}", json={"content": {"summary": f"edit-{n}"}}, headers=H
        )
        assert response.status_code == 200, response.text
        return int(response.json()["version"])

    with ThreadPoolExecutor(max_workers=4) as pool:
        versions = sorted(pool.map(edit, range(4)))
    assert versions == [2, 3, 4, 5]
    for version in versions:
        assert client.get(f"{BASE}/latest", params={"version": version}).status_code == 200


def test_tenant_scope_hides_other_org_visit(client: TestClient) -> None:
    seed_visit(org_id="org-a")
    recording_id = seed_long_transcript(segments=2, chars=40)
    own = _generate(client, {"recording_id": recording_id}, **{"X-Org-Id": "org-a"})
    assert own.status_code == 202, own.text
    foreign = _generate(client, {"notes_text": "客户需要四十个工位，下周三之前给出正式方案与报价。"}, **{"X-Org-Id": "org-b"})
    assert foreign.status_code == 404
    assert client.get(f"{BASE}/latest", headers={"X-Org-Id": "org-b"}).status_code == 404
    assert client.get(f"{BASE}/latest", headers={"X-Org-Id": "org-a"}).status_code == 200


# ------------------------------------------------------------- review queue


def test_completion_pushes_l1_review_to_visit_owner(client: TestClient) -> None:
    seed_visit(owner_id="u-owner")
    recording_id = seed_long_transcript(segments=3, chars=40)
    task_id = _generate(client, {"recording_id": recording_id}).json()["task_id"]
    item = [i for i in REVIEW_QUEUE.items if i.task_id == task_id][0]
    assert item.level == "L1" and item.reviewer_id == "u-owner" and item.version == 1


def test_stored_content_is_unicode_json(client: TestClient) -> None:
    seed_visit()
    notes = "客户需要四十个工位，下周三之前给出正式方案与报价。"
    _generate(client, {"notes_text": notes})
    content = client.get(f"{BASE}/latest").json()["content"]
    assert json.dumps(content, ensure_ascii=False).isascii() is False
    assert content["needs"][0]["description"].startswith("客户提到")
