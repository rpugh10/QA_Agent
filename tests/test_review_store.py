from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.reviews import ReviewStore


def test_expiry_capacity_and_copies(clarification_plan):
    now = datetime.now(timezone.utc)
    store = ReviewStore(capacity=1, ttl=timedelta(seconds=10), clock=lambda: now)
    review = store.create(clarification_plan, "Rule")
    review.questions.clear()
    assert store.get(review.review_id).questions
    with pytest.raises(HTTPException) as error:
        store.create(clarification_plan, "Rule")
    assert error.value.status_code == 503
    now += timedelta(seconds=10)
    with pytest.raises(HTTPException) as error:
        store.get(review.review_id)
    assert error.value.status_code == 404
    assert store.create(clarification_plan, "Rule").review_id != review.review_id
