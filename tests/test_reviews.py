"""Review lifecycle tests; no real provider calls."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException


def create_review(client, monkeypatch, plan):
    from app import main
    monkeypatch.setattr(main, "analyze_specification", lambda *_: plan)
    response = client.post("/upload", files={"file": ("api.json",
        b'{"openapi":"3.0.3","info":{"title":"API","version":"1"},"paths":{}}',
        "application/json")}, data={"rule": "Health must return 200"})
    assert response.status_code == 200
    return response.json()["review_id"]


def test_review_answers_are_separate_and_versioned(client, monkeypatch, clarification_plan):
    review_id = create_review(client, monkeypatch, clarification_plan)
    url = f"/reviews/{review_id}"
    original = client.get(url).json()
    question_id = original["questions"][0]["question_id"]
    payload = {"revision": 1, "answers": [{"question_id": question_id, "answer": "  GET /health  "}]}
    response = client.post(url + "/answers", json=payload)
    assert response.status_code == 200
    updated = response.json()
    assert updated["questions"][0]["answer"] == "GET /health"
    assert updated["plan"] == original["plan"]
    assert updated["revision"] == 2
    assert updated["expires_at"] == original["expires_at"]
    assert client.get(url).json() == updated
    assert client.post(url + "/answers", json=payload).status_code == 409


@pytest.mark.parametrize("answer", ["", "   ", 123, None])
def test_invalid_answer_rejected(client, monkeypatch, clarification_plan, answer):
    review_id = create_review(client, monkeypatch, clarification_plan)
    url = f"/reviews/{review_id}"
    original = client.get(url).json()
    response = client.post(url + "/answers", json={"revision": 1, "answers": [{
        "question_id": original["questions"][0]["question_id"], "answer": answer,
    }]})
    assert response.status_code == 422
    assert client.get(url).json() == original


def test_cross_review_and_duplicate_answers_are_atomic(client, monkeypatch, clarification_plan):
    first = create_review(client, monkeypatch, clarification_plan)
    second = create_review(client, monkeypatch, clarification_plan)
    original = client.get(f"/reviews/{first}").json()
    own = original["questions"][0]["question_id"]
    other = client.get(f"/reviews/{second}").json()["questions"][0]["question_id"]
    for ids in ([own, other], [own, own]):
        response = client.post(f"/reviews/{first}/answers", json={
            "revision": 1, "answers": [{"question_id": key, "answer": "Answer"} for key in ids],
        })
        assert response.status_code == 400
        assert client.get(f"/reviews/{first}").json() == original


def test_missing_review(client):
    assert client.get("/reviews/missing").status_code == 404
