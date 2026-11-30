from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from test_reviews import create_review


@pytest.fixture
def ready_plan():
    from app.plan_models import TestPlan
    return TestPlan(cases=[{
        "name": "Health status", "requirement_references": ["Business rule"],
        "request": {"method": "GET", "path": "/health"},
        "setup_requirements": [],
        "expected_behavior": [{"description": "Returns 200", "status_code": 200,
                               "requirement_reference": "Business rule"}],
        "clarification_questions": [],
    }], clarification_questions=[])


def test_explicit_approval_and_execution_guard(client, monkeypatch, ready_plan):
    from app import main
    review_id = create_review(client, monkeypatch, ready_plan)
    store = main.app.state.review_store
    with pytest.raises(HTTPException) as error:
        store.require_approved(review_id, 1)
    assert error.value.status_code == 409
    url = f"/reviews/{review_id}/approve"
    payload = {"revision": 1, "approve": True}
    response = client.post(url, json=payload)
    assert response.status_code == 200
    assert response.json()["approved_revision"] == 1
    assert response.json()["revision"] == 1
    assert client.post(url, json=payload).json() == response.json()
    snapshot = store.require_approved(review_id, 1)
    snapshot.cases.clear()
    assert store.require_approved(review_id, 1).cases
    assert client.post(url, json={"revision": 2, "approve": True}).status_code == 409
    with pytest.raises(HTTPException):
        store.require_approved(review_id, 2)
    store.replace_plan(review_id, 1, ready_plan)
    assert store.get(review_id).approved_revision is None
    with pytest.raises(HTTPException):
        store.require_approved(review_id, 2)


@pytest.mark.parametrize("value", [False, "true", 1, None])
def test_approval_requires_boolean_true(client, monkeypatch, ready_plan, value):
    review_id = create_review(client, monkeypatch, ready_plan)
    assert client.post(f"/reviews/{review_id}/approve", json={
        "revision": 1, "approve": value,
    }).status_code == 422


def test_approval_missing_confirmation(client, monkeypatch, ready_plan):
    review_id = create_review(client, monkeypatch, ready_plan)
    assert client.post(f"/reviews/{review_id}/approve", json={"revision": 1}).status_code == 422
    assert client.post("/reviews/missing/approve", json={"revision": 1, "approve": True}).status_code == 404


def test_answered_questions_still_block_approval(client, monkeypatch, clarification_plan):
    review_id = create_review(client, monkeypatch, clarification_plan)
    url = f"/reviews/{review_id}"
    assert client.post(url + "/approve", json={"revision": 1, "approve": True}).status_code == 409
    question_id = client.get(url).json()["questions"][0]["question_id"]
    client.post(url + "/answers", json={"revision": 1, "answers": [{
        "question_id": question_id, "answer": "GET /health",
    }]})
    assert client.post(url + "/approve", json={"revision": 2, "approve": True}).status_code == 409


def test_case_question_blocks_approval(client, monkeypatch, ready_plan, clarification_plan):
    ready_plan.cases[0].clarification_questions = clarification_plan.clarification_questions
    review_id = create_review(client, monkeypatch, ready_plan)
    assert client.post(f"/reviews/{review_id}/approve", json={"revision": 1, "approve": True}).status_code == 409


def test_expiry_removes_approval(ready_plan):
    from app.reviews import ApprovalRequest, ReviewStore
    now = datetime.now(timezone.utc)
    store = ReviewStore(clock=lambda: now, ttl=timedelta(seconds=1))
    review = store.create(ready_plan, "Rule")
    request = ApprovalRequest(revision=1, approve=True)
    store.approve(review.review_id, request)
    now += timedelta(seconds=1)
    for operation in (lambda: store.approve(review.review_id, request),
                      lambda: store.require_approved(review.review_id, 1)):
        with pytest.raises(HTTPException) as error:
            operation()
        assert error.value.status_code == 404
