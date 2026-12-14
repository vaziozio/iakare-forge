"""Evaluation answers, kept only where a project opted in (ADR-0050): sealed, redacted, expiring, readable by editors,
every read audited, never for runs started before the choice, deleted when the project stops keeping them."""

from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import select, update

from iakare_api.models import AuditEvent, EvalTranscript
from iakare_api.runtime import transcripts
from tests.integration.test_online_eval import online  # noqa: F401 - the fixture is used by name
from tests.integration.test_release_gate import evaluate
from tests.runtime.test_agent_actions import VALUES

QUESTION = "amanhã 10h com a Ana, meu email é ana.paula@example.com e CPF 529.982.247-25"


def _upload(client, sid: str) -> str:
    case = {
        "id": "book",
        "now": "2026-12-08T09:00:00-03:00",
        "sessionValues": VALUES,
        "turns": [{"user": QUESTION, "expect": {"proposed": {"tool": "book"}}}],
    }
    r = client.post(f"/api/v1/stacks/{sid}/eval/datasets", params={"name": "golden"}, content=json.dumps(case) + "\n")
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def test_answers_are_kept_only_after_opting_in_sealed_and_redacted(online):  # noqa: F811
    client, state, sid, _, app = online()
    project = client.get(f"/api/v1/stacks/{sid}").json()["projectId"]
    setting = f"/api/v1/projects/{project}/eval-transcripts"
    dataset = _upload(client, sid)

    # Default: nothing kept, as before (ADR-0018).
    assert client.get(setting).json() | {"maxDays": 0} == {
        "projectId": project,
        "setting": None,
        "canEdit": True,
        "sealing": True,
        "maxDays": 0,
    }
    before = evaluate(client, app, state, sid, dataset, 1)
    off = client.get(f"/api/v1/stacks/{sid}/eval/runs/{before}/transcripts").json()
    assert off["kept"] is False and off["items"] == []

    assert client.put(setting, json={"keepDays": 0}).status_code == 422
    assert client.put(setting, json={"keepDays": 91}).status_code == 422
    assert client.put(setting, json={"keepDays": 7}).json()["setting"] == {"keepDays": 7}
    run = evaluate(client, app, state, sid, dataset, 1)
    assert client.get(f"/api/v1/stacks/{sid}/eval/runs/{before}/transcripts").json()["kept"] is False  # not retroactive

    got = client.get(f"/api/v1/stacks/{sid}/eval/runs/{run}/transcripts", params={"caseId": "book"}).json()
    assert got["kept"] is True and got["keepDays"] == 7
    [turn] = got["items"]
    assert (turn["caseId"], turn["target"], turn["repetition"], turn["turn"]) == ("book", "r1", 1, 1)
    assert "ana.paula@example.com" not in turn["question"] and "529.982.247-25" not in turn["question"]
    assert "[redacted email]" in turn["question"] and turn["redactions"]["email"] == 1 and turn["redactions"]["cpf"] == 1
    assert turn["answer"] and turn["pendingTool"] == "book"
    assert "arguments" not in json.dumps(turn) and turn["expiresAt"].endswith("+00:00")

    # At rest: sealed, nothing readable in the row; the quality overview says the run kept its answers.
    with app.state.db.worker() as s:
        [row] = s.scalars(select(EvalTranscript).where(EvalTranscript.run_id == run)).all()
        assert b"Ana" not in row.ciphertext and b"book" not in row.ciphertext
        reads = s.scalars(select(AuditEvent).where(AuditEvent.action == "eval.transcript.read")).all()
        assert [e.target_id for e in reads] == [run]
    runs = {r["id"]: r for r in client.get(f"/api/v1/projects/{project}/quality").json()["runs"]}
    assert (runs[run]["answersKept"], runs[before]["answersKept"]) == (7, None)

    # Past their date they are not served, and the worker's retention pass deletes them.
    with app.state.db.worker() as s:
        s.execute(update(EvalTranscript).values(expires_at=EvalTranscript.expires_at - timedelta(days=8)))
        s.commit()
    assert client.get(f"/api/v1/stacks/{sid}/eval/runs/{run}/transcripts").json()["items"] == []
    from iakare_api.runtime.worker import Worker

    assert Worker(app.state.db, app.state.runtime, app.state.registry).purge_sessions()["evalTranscripts"] == 1


def test_stopping_deletes_what_was_kept(online):  # noqa: F811
    client, state, sid, _, app = online()
    project = client.get(f"/api/v1/stacks/{sid}").json()["projectId"]
    client.put(f"/api/v1/projects/{project}/eval-transcripts", json={"keepDays": 30})
    run = evaluate(client, app, state, sid, _upload(client, sid), 1)
    assert client.get(f"/api/v1/stacks/{sid}/eval/runs/{run}/transcripts").json()["items"]

    cleared = client.delete(f"/api/v1/projects/{project}/eval-transcripts").json()
    assert cleared["setting"] is None and cleared["deletedTurns"] == 1
    assert client.get(f"/api/v1/stacks/{sid}/eval/runs/{run}/transcripts").json()["items"] == []
    with app.state.db.worker() as s:
        actions = [e.action for e in s.scalars(select(AuditEvent).where(AuditEvent.target_id == project))]
    assert "project.eval_transcripts.set" in actions and "project.eval_transcripts.clear" in actions


def test_without_a_master_key_nothing_is_kept(online):  # noqa: F811
    client, _, sid, _, app = online()
    project = client.get(f"/api/v1/stacks/{sid}").json()["projectId"]
    app.state.runtime.cipher = None
    r = client.put(f"/api/v1/projects/{project}/eval-transcripts", json={"keepDays": 7})
    assert r.status_code == 409 and "IAKARE_SECRETS_MASTER_KEY" in r.json()["detail"]
    assert client.get(f"/api/v1/projects/{project}/eval-transcripts").json()["sealing"] is False


def test_a_long_answer_is_cut_to_fit_one_sealed_turn():
    record = transcripts.turn_record("q", type("R", (), {"answer": "x" * 50_000, "tool_calls": [], "citations": []})())
    assert record["truncated"] is True and len(record["answer"]) == transcripts.MAX_ANSWER
