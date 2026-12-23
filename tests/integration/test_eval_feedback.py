"""People's votes on evaluation answers (ADR-0061): only on kept answers, every change kept, never read by the gate."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from iakare_api.models import AuditEvent, EvalFeedback, EvalResult, EvalTranscript, utcnow
from tests.integration.test_eval_transcripts import _upload
from tests.integration.test_online_eval import online  # noqa: F401 - the fixture is used by name
from tests.integration.test_release_gate import evaluate

TURN = {"target": "r1", "caseId": "book", "repetition": 1, "turn": 1}


@pytest.fixture
def kept(online):  # noqa: F811
    client, state, sid, _, app = online()
    project = client.get(f"/api/v1/stacks/{sid}").json()["projectId"]
    assert client.put(f"/api/v1/projects/{project}/eval-transcripts", json={"keepDays": 7}).status_code == 200
    run = evaluate(client, app, state, sid, _upload(client, sid), 1)
    return client, app, project, f"/api/v1/stacks/{sid}/eval/runs/{run}"


def _judged(app, label: str) -> None:
    """Give the turn a rubric verdict, as a judge would have stored it."""
    with app.state.db.worker() as s:
        [row] = s.scalars(select(EvalResult)).all()
        data = json.loads(json.dumps(row.data))
        data["turns"][0]["judged"] = [{"metric": "task_success", "status": "evaluated", "score": 0.0, "label": label, "reason": None}]
        row.data = data
        s.commit()


def test_a_changed_vote_keeps_the_earlier_one_and_the_gate_ignores_votes(kept):
    client, app, _, url = kept
    gate, junit = client.get(f"{url}/gate").json(), client.get(f"{url}/gate", params={"format": "junit"}).text
    empty = client.get(f"{url}/feedback").json()
    assert empty == {"items": [], "up": 0, "down": 0, "agreement": {"checks": None, "judge": None}}

    up = client.put(f"{url}/feedback", json=TURN | {"vote": "up"}).json()
    assert (up["up"], up["down"]) == (1, 0) and up["agreement"]["judge"] is None  # no rubric was judged
    assert up["agreement"]["checks"] == {"compared": 1, "agreed": 1}
    assert client.put(f"{url}/feedback", json=TURN | {"vote": "up"}).json() == up  # the same vote adds nothing

    client.put(f"{url}/feedback", json=TURN | {"vote": "down", "reason": "incomplete"})
    now = client.get(f"{url}/feedback").json()  # as after a reload
    [item] = now["items"]
    assert (item["vote"], item["reason"], item["mine"]) == ("down", "incomplete", True)
    assert [v["vote"] for v in item["earlier"]] == ["up"] and item["at"].endswith("+00:00")
    assert now["agreement"]["checks"] == {"compared": 1, "agreed": 0}

    _judged(app, "fail")
    assert client.get(f"{url}/feedback").json()["agreement"]["judge"] == {"compared": 1, "agreed": 1}

    assert client.get(f"{url}/gate").json() == gate
    assert client.get(f"{url}/gate", params={"format": "junit"}).text == junit

    cleared = client.put(f"{url}/feedback", json=TURN | {"vote": None}).json()
    assert (cleared["up"], cleared["down"], cleared["agreement"]) == (0, 0, {"checks": None, "judge": None})
    assert [v["vote"] for v in cleared["items"][0]["earlier"]] == ["up", "down"]
    with app.state.db.worker() as s:
        assert len(s.scalars(select(AuditEvent).where(AuditEvent.action == "eval.feedback")).all()) == 3


def test_a_vote_needs_an_answer_that_can_be_read(kept):
    client, app, project, url = kept
    for wrong in ({"caseId": "other"}, {"target": "r2"}, {"turn": 2}, {"repetition": 2}):
        r = client.put(f"{url}/feedback", json=TURN | {"vote": "up"} | wrong)
        assert r.status_code == 409 and r.json()["title"] == "No answer to vote on", wrong
    assert client.put(f"{url}/feedback", json=TURN | {"vote": "up"}).status_code == 200

    with app.state.db.worker() as s:
        s.execute(update(EvalTranscript).values(expires_at=EvalTranscript.expires_at - timedelta(days=8)))
        s.commit()
    assert client.put(f"{url}/feedback", json=TURN | {"vote": "down"}).status_code == 409  # expired
    client.delete(f"/api/v1/projects/{project}/eval-transcripts")
    assert client.get(f"{url}/feedback").json()["up"] == 1  # votes hold no text and outlive the answers
    assert client.put(f"{url}/feedback", json=TURN | {"vote": None}).json()["up"] == 0  # and can be withdrawn


def test_no_free_text_and_a_reason_only_with_a_thumbs_down(kept):
    client, _, _, url = kept
    for bad in (
        {"vote": "up", "reason": "incorrect"},
        {"vote": "down", "reason": "call Ana"},
        {"vote": "down", "comment": "x"},
        {"vote": "meh"},
    ):
        assert client.put(f"{url}/feedback", json=TURN | bad).status_code == 422, bad


def test_people_vote_separately_and_two_votes_at_once_leave_one(kept):
    client, app, _, url = kept
    run_id = url.rsplit("/", 1)[1]
    client.put(f"{url}/feedback", json=TURN | {"vote": "up"})
    with app.state.db.worker() as s:
        mine = s.scalars(select(EvalFeedback)).one()
        same = {"tenant_id": mine.tenant_id, "run_id": run_id, "target": "r1", "case_id": "book", "repetition": 1, "turn": 1}
        s.add(EvalFeedback(**same, actor="ana", version=1, vote="down", reason="unclear", created_at=utcnow()))
        s.commit()
    both = client.get(f"{url}/feedback").json()
    assert (both["up"], both["down"]) == (1, 1) and both["agreement"]["checks"] == {"compared": 2, "agreed": 1}
    assert {i["by"]: i["mine"] for i in both["items"]}["ana"] is False

    with app.state.db.worker() as s:  # the version number is unique per person and turn
        s.add(EvalFeedback(**same, actor="ana", version=1, vote="up"))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()


def test_another_design_or_run_is_not_found(kept):
    client, _, _, url = kept
    missing = url.rsplit("/", 1)[0] + "/nope/feedback"
    assert client.get(missing).status_code == 404
    assert client.put(missing, json=TURN | {"vote": "up"}).status_code == 404
