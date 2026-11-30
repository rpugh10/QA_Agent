"""HTTP-to-runner approval tests. The recording runner executes no code."""

from datetime import datetime, timedelta, timezone

import pytest

from test_approval import ready_plan
from test_reviews import create_review


class RecordingRunner:
    def __init__(self):
        self.jobs = []

    def submit(self, job):
        from app.execution import DispatchReceipt
        self.jobs.append(job)
        return DispatchReceipt(job_id="test-job", review_id=job.review_id, revision=job.revision)


@pytest.fixture
def runner(client, monkeypatch):
    from app import main
    instance = RecordingRunner()
    monkeypatch.setattr(main.app.state, "runner", instance)
    return instance


def test_unapproved_then_approved_http_handoff(client, monkeypatch, ready_plan, runner):
    review_id = create_review(client, monkeypatch, ready_plan)
    url = f"/reviews/{review_id}"
    assert client.post(url + "/execute", json={"revision": 1}).status_code == 409
    assert runner.jobs == []
    assert client.post(url + "/approve", json={"revision": 1, "approve": True}).status_code == 200
    assert client.post(url + "/execute", json={"revision": 2}).status_code == 409
    assert runner.jobs == []
    response = client.post(url + "/execute", json={"revision": 1})
    assert response.status_code == 202
    assert response.json() == {"job_id": "test-job", "review_id": review_id,
                               "revision": 1, "status": "accepted"}
    assert len(runner.jobs) == 1
    assert runner.jobs[0].plan == ready_plan
    runner.jobs[0].plan.cases.clear()
    assert client.get(url).json()["plan"]["cases"]


def test_replacement_invalidates_dispatch(client, monkeypatch, ready_plan, runner):
    from app import main
    review_id = create_review(client, monkeypatch, ready_plan)
    url = f"/reviews/{review_id}"
    client.post(url + "/approve", json={"revision": 1, "approve": True})
    main.app.state.review_store.replace_plan(review_id, 1, ready_plan)
    for revision in (1, 2):
        assert client.post(url + "/execute", json={"revision": revision}).status_code == 409
    assert not runner.jobs


def test_unresolved_review_never_reaches_runner(client, monkeypatch, clarification_plan, runner):
    review_id = create_review(client, monkeypatch, clarification_plan)
    url = f"/reviews/{review_id}"
    question_id = client.get(url).json()["questions"][0]["question_id"]
    client.post(url + "/answers", json={"revision": 1, "answers": [{
        "question_id": question_id, "answer": "GET /health",
    }]})
    assert client.post(url + "/execute", json={"revision": 2}).status_code == 409
    assert not runner.jobs


def test_expired_approved_review_never_reaches_runner(client, monkeypatch, ready_plan, runner):
    from app import main
    from app.reviews import ReviewStore
    now = datetime.now(timezone.utc)
    main.app.state.review_store = ReviewStore(clock=lambda: now, ttl=timedelta(seconds=1))
    review_id = create_review(client, monkeypatch, ready_plan)
    url = f"/reviews/{review_id}"
    client.post(url + "/approve", json={"revision": 1, "approve": True})
    now += timedelta(seconds=1)
    assert client.post(url + "/execute", json={"revision": 1}).status_code == 404
    assert not runner.jobs


def test_disabled_runner_fails_closed(client, monkeypatch, ready_plan):
    from app import main
    from app.execution import DisabledRunner
    main.app.state.runner = DisabledRunner()
    review_id = create_review(client, monkeypatch, ready_plan)
    url = f"/reviews/{review_id}"
    client.post(url + "/approve", json={"revision": 1, "approve": True})
    response = client.post(url + "/execute", json={"revision": 1})
    assert response.status_code == 503
    assert "No tests were dispatched" in response.json()["detail"]


@pytest.mark.parametrize("body", [{}, {"revision": 0}, {"revision": "1"},
                                     {"revision": 1, "plan": {}},
                                     {"revision": 1, "approved": True}])
def test_client_cannot_supply_plan_or_permission(client, runner, body):
    assert client.post("/reviews/anything/execute", json=body).status_code == 422
    assert not runner.jobs


def test_unknown_review(client, runner):
    assert client.post("/reviews/missing/execute", json={"revision": 1}).status_code == 404
    assert not runner.jobs
