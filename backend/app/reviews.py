"""Temporary review state for a single-process development server."""

from datetime import datetime, timedelta, timezone
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field

from app.plan_models import ClarificationQuestion, NonBlank, PlanModel, TestPlan


class ClarificationAnswer(PlanModel):
    question_id: NonBlank
    answer: NonBlank = Field(max_length=10000)


class AnswerSubmission(PlanModel):
    revision: int = Field(ge=1)
    answers: list[ClarificationAnswer] = Field(min_length=1, max_length=100)


class ReviewQuestion(PlanModel):
    question_id: str
    case_index: int | None
    clarification: ClarificationQuestion
    answer: NonBlank | None = None


class PlanReview(PlanModel):
    review_id: str
    expires_at: datetime
    revision: int
    rule: str
    plan: TestPlan
    questions: list[ReviewQuestion]


class ReviewStore:
    def __init__(self, ttl=timedelta(hours=1), capacity=100, clock=None):
        self._reviews: dict[str, PlanReview] = {}
        self._lock = Lock()
        self._ttl = ttl
        self._capacity = capacity
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def _cleanup(self):
        now = self._clock()
        for key in list(self._reviews):
            if self._reviews[key].expires_at <= now:
                del self._reviews[key]

    def _get(self, review_id):
        review = self._reviews.get(review_id)
        if review is None:
            raise HTTPException(404, "Review not found or expired. Upload again to create a review.")
        return review

    def create(self, plan: TestPlan, rule: str) -> PlanReview:
        with self._lock:
            self._cleanup()
            if len(self._reviews) >= self._capacity:
                raise HTTPException(503, "Review storage is full. Try again after existing reviews expire.")
            questions = []
            groups = [(None, plan.clarification_questions)] + [
                (index, case.clarification_questions) for index, case in enumerate(plan.cases)
            ]
            for case_index, clarifications in groups:
                for question in clarifications:
                    questions.append(ReviewQuestion(
                        question_id=str(uuid4()), case_index=case_index,
                        clarification=question.model_copy(deep=True),
                    ))
            review = PlanReview(
                review_id=str(uuid4()), expires_at=self._clock() + self._ttl,
                revision=1, rule=rule, plan=plan.model_copy(deep=True), questions=questions,
            )
            self._reviews[review.review_id] = review
            return review.model_copy(deep=True)

    def get(self, review_id: str) -> PlanReview:
        with self._lock:
            self._cleanup()
            return self._get(review_id).model_copy(deep=True)

    def answer(self, review_id: str, submission: AnswerSubmission) -> PlanReview:
        with self._lock:
            self._cleanup()
            review = self._get(review_id)
            if submission.revision != review.revision:
                raise HTTPException(409, "Review changed. Fetch it again before submitting answers.")
            by_id = {question.question_id: question for question in review.questions}
            ids = [answer.question_id for answer in submission.answers]
            if len(ids) != len(set(ids)):
                raise HTTPException(400, "Submit each question only once per request.")
            if any(question_id not in by_id for question_id in ids):
                raise HTTPException(400, "An answer references a question outside this review.")
            # Validate the entire batch before making any changes.
            for answer in submission.answers:
                by_id[answer.question_id].answer = answer.answer
            review.revision += 1
            return review.model_copy(deep=True)
