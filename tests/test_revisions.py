from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from test_reviews import create_review


def test_revision_context_reaches_provider_and_invalid_output_is_retried(client, monkeypatch, clarification_plan):
    import json
    from types import SimpleNamespace
    from app import main, try_nemotron as provider
    _, url = answered_review(client, monkeypatch, clarification_plan)
    create = Mock(side_effect=[
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="not json"))]),
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=clarification_plan.model_dump_json()))]),
    ])
    monkeypatch.setattr(provider.client.chat.completions, "create", create)
    monkeypatch.setattr(main, "analyze_specification", provider.analyze_specification)
    assert client.post(url + "/revise", json={"revision": 2}).status_code == 200
    assert create.call_count == 2
    for call in create.call_args_list:
        payload = json.loads(call.kwargs["messages"][1]["content"][0]["text"])
        assert payload["review_context"]["clarifications"][0]["answer"] == "Use GET /health"
        assert payload["openapi_specification"]["openapi"] == "3.0.3"
        assert "business_rules" in payload


def answered_review(client, monkeypatch, plan):
    review_id = create_review(client, monkeypatch, plan)
    url = f"/reviews/{review_id}"
    question = client.get(url).json()["questions"][0]
    client.post(url + "/answers", json={"revision": 1, "answers": [{
        "question_id": question["question_id"], "answer": "Use GET /health",
    }]})
    return review_id, url


def test_revision_preserves_sources_and_clears_approval(client, monkeypatch, clarification_plan):
    from app import main
    review_id, url = answered_review(client, monkeypatch, clarification_plan)
    store = main.app.state.review_store
    # Seed a future approval to verify invalidation; there is no approval endpoint yet.
    store._reviews[review_id].approved_revision = 2
    before = client.get(url).json()
    generate = Mock(return_value=clarification_plan)
    monkeypatch.setattr(main, "analyze_specification", generate)
    response = client.post(url + "/revise", json={"revision": 2})
    assert response.status_code == 200
    after = response.json()
    assert after["revision"] == 3
    assert after["approved_revision"] is None
    assert after["expires_at"] == before["expires_at"]
    assert after["questions"][0]["question_id"] != before["questions"][0]["question_id"]
    assert after["questions"][0]["answer"] is None
    assert after["clarification_history"] == before["questions"]
    args, kwargs = generate.call_args
    assert args[0]["openapi"] == "3.0.3"
    assert kwargs["review_context"]["clarifications"][0]["answer"] == "Use GET /health"
    assert "specification" not in after
    assert client.post(url + "/revise", json={"revision": 2}).status_code == 409


def test_revision_failure_keeps_review(client, monkeypatch, clarification_plan):
    from app import main
    from app.try_nemotron import InvalidPlanError
    _, url = answered_review(client, monkeypatch, clarification_plan)
    before = client.get(url).json()
    monkeypatch.setattr(main, "analyze_specification", Mock(side_effect=InvalidPlanError()))
    assert client.post(url + "/revise", json={"revision": 2}).status_code == 502
    assert client.get(url).json() == before


def test_concurrent_answer_prevents_replacement(client, monkeypatch, clarification_plan):
    from app import main
    _, url = answered_review(client, monkeypatch, clarification_plan)
    question_id = client.get(url).json()["questions"][0]["question_id"]
    def generate(*args, **kwargs):
        client.post(url + "/answers", json={"revision": 2, "answers": [{
            "question_id": question_id, "answer": "New answer",
        }]})
        return clarification_plan
    monkeypatch.setattr(main, "analyze_specification", generate)
    assert client.post(url + "/revise", json={"revision": 2}).status_code == 409
    assert client.get(url).json()["questions"][0]["answer"] == "New answer"


def test_revision_requires_answers(client, monkeypatch, clarification_plan):
    review_id = create_review(client, monkeypatch, clarification_plan)
    assert client.post(f"/reviews/{review_id}/revise", json={"revision": 1}).status_code == 409


def test_store_revalidates_model_and_answer_invalidates_approval(clarification_plan):
    from app.reviews import AnswerSubmission, ReviewStore
    from pydantic import ValidationError
    store = ReviewStore()
    review = store.create(clarification_plan, "Rule", {})
    invalid = clarification_plan.model_copy(update={"cases": [], "clarification_questions": []})
    with pytest.raises(ValidationError):
        store.replace_plan(review.review_id, 1, invalid)
    assert store.get(review.review_id).revision == 1
    store._reviews[review.review_id].approved_revision = 1
    updated = store.answer(review.review_id, AnswerSubmission(revision=1, answers=[{
        "question_id": review.questions[0].question_id, "answer": "Answer",
    }]))
    assert updated.approved_revision is None
