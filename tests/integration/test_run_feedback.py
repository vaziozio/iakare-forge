"""Votes on real requests (ADR-0062): only by the caller that made the request, no text, every change kept."""

from __future__ import annotations

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from iakare_api.models import Run, RunFeedback
from iakare_runtime.providers.base import Completion
from tests.integration.test_actions_api import booking_rt  # noqa: F401 - the fixture is used by name
from tests.integration.test_app_keys import as_key, new_key
from tests.runtime.fakes import ScriptedProvider
from tests.runtime.test_agent_actions import VALUES


@pytest.fixture
def app_rt(booking_rt):  # noqa: F811
    client, state, sid, _, app = booking_rt

    def ask(headers: dict[str, str] | None = None) -> str:
        state["provider"] = ScriptedProvider([Completion("Temos horário às 10h.", "scripted", 9, 3)])
        r = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "oi", "sessionValues": VALUES}, headers=headers or {})
        assert r.status_code == 200, r.text
        return str(r.json()["runId"])

    def vote(run: str, body: dict, headers: dict[str, str] | None = None):
        return client.put(f"/runtime/v1/apps/{sid}/runs/{run}/feedback", json=body, headers=headers or {})

    return client, app, sid, ask, vote


def test_a_changed_vote_keeps_the_earlier_one(app_rt):
    client, app, sid, ask, vote = app_rt
    run = ask()
    assert vote(run, {"vote": None}).json() == {"runId": run, "vote": None, "reason": None, "at": None}
    up = vote(run, {"vote": "up"}).json()
    assert up["vote"] == "up" and up["at"].endswith("+00:00")
    assert vote(run, {"vote": "up"}).json() == up  # the same vote adds nothing
    vote(run, {"vote": "down", "reason": "incomplete"})

    detail = client.get(f"/api/v1/stacks/{sid}/runs/{run}").json()
    assert [(v["vote"], v["reason"]) for v in detail["votes"]] == [("up", None), ("down", "incomplete")]
    [row] = client.get(f"/api/v1/stacks/{sid}/runs").json()["items"]
    assert row["vote"]["vote"] == "down"

    assert vote(run, {"vote": None}).json()["vote"] is None
    assert client.get(f"/api/v1/stacks/{sid}/runs").json()["items"][0]["vote"] is None
    with app.state.db.worker() as s:
        s.add(RunFeedback(tenant_id="local", run_id=run, version=3, vote="up"))  # two votes at once: one version wins
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()


def test_only_the_caller_that_made_the_request_votes(app_rt):
    client, _, sid, ask, vote = app_rt
    backend = new_key(client, sid, name="backend", assertPrincipal=True)["key"]
    other = new_key(client, sid, name="other", assertPrincipal=True)["key"]
    by_key, studio, asked_as = ask(as_key(backend, "ana")), ask(), ask({"X-Iakare-Principal": "ana"})

    for run, headers in (
        (by_key, as_key(other, "ana")),  # another key
        (by_key, as_key(backend, "bruno")),  # the same key for another end user
        (by_key, as_key(backend)),  # and for nobody in particular
        (by_key, {}),
        (by_key, {"X-Iakare-Principal": "ana"}),  # the studio asking as the same person
        (studio, as_key(backend, "ana")),
        (studio, {"X-Iakare-Principal": "ana"}),
        (asked_as, as_key(backend, "ana")),
        (asked_as, {}),
        ("nope", {}),
    ):
        r = vote(run, {"vote": "up"}, headers)
        assert r.status_code == 404 and r.json()["title"] == "Run not found", headers
    assert vote(by_key, {"vote": "up"}, as_key(backend, "ana")).status_code == 200
    assert vote(studio, {"vote": "up"}).status_code == 200
    assert vote(asked_as, {"vote": "up"}, {"X-Iakare-Principal": "ana"}).status_code == 200


def test_the_online_summary_counts_the_studio_and_the_apps_apart(app_rt):
    client, _, sid, ask, vote = app_rt
    url = f"/api/v1/stacks/{sid}/eval/online"
    assert client.get(url).json()["votes"] == {"studio": {"up": 0, "down": 0}, "apps": {"up": 0, "down": 0}, "reasons": {}}
    site = as_key(new_key(client, sid)["key"])
    vote(ask(), {"vote": "up"})
    vote(ask(site), {"vote": "down", "reason": "incorrect"}, site)
    changed, withdrawn = ask(site), ask(site)
    for run, last in ((changed, "up"), (withdrawn, None)):
        vote(run, {"vote": "down", "reason": "unclear"}, site)
        vote(run, {"vote": last}, site)
    assert client.get(url).json()["votes"] == {
        "studio": {"up": 1, "down": 0},
        "apps": {"up": 1, "down": 1},
        "reasons": {"incorrect": 1},
    }
    assert client.get(url, params={"revision": 99}).json()["votes"]["studio"]["up"] == 0


def test_no_free_text_and_only_a_real_request_with_an_answer(app_rt):
    _, app, _, ask, vote = app_rt
    run = ask()
    for bad in ({"vote": "up", "reason": "incorrect"}, {"vote": "down", "reason": "call Ana"}, {"vote": "down", "comment": "x"}, {}):
        assert vote(run, bad).status_code == 422, bad
    for change, status in (({"status": "failed"}, 409), ({"status": "succeeded", "source": "eval"}, 404)):
        with app.state.db.worker() as s:
            s.execute(update(Run).where(Run.id == run).values(**change))
            s.commit()
        assert vote(run, {"vote": "up"}).status_code == status, change
    with app.state.db.worker() as s:
        assert s.scalars(select(RunFeedback)).all() == []
