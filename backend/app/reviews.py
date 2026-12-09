"""Temporary review state for a single-process development server."""

from datetime import datetime, timedelta, timezone
from threading import Lock
from uuid import uuid4
from copy import deepcopy

from fastapi import HTTPException
from pydantic import Field, field_validator

from app.plan_models import ClarificationQuestion, NonBlank, PlanModel, TestPlan


class ClarificationAnswer(PlanModel):
    question_id: NonBlank
    answer: NonBlank = Field(max_length=10000)


class AnswerSubmission(PlanModel):
    revision: int = Field(ge=1)
    answers: list[ClarificationAnswer] = Field(min_length=1, max_length=100)


class RevisionRequest(PlanModel):
    revision: int = Field(ge=1)


class ApprovalRequest(RevisionRequest):
    approve: bool = Field(strict=True)

    @field_validator("approve")
    @classmethod
    def require_explicit_approval(cls, value):
        if not value:
            raise ValueError("Approval requires approve=true.")
        return value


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
    approved_revision: int | None = None
    clarification_history: list[ReviewQuestion] = Field(default_factory=list)
    target_id: str | None = None


class ReviewStore:
    def __init__(self, ttl=timedelta(hours=1), capacity=100, clock=None):
        self._reviews: dict[str, PlanReview] = {}
        self._specifications: dict[str, dict] = {}
        self._lock = Lock()
        self._ttl = ttl
        self._capacity = capacity
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def _cleanup(self):
        now = self._clock()
        for key in list(self._reviews):
            if self._reviews[key].expires_at <= now:
                del self._reviews[key]
                self._specifications.pop(key, None)

    def _get(self, review_id):
        review = self._reviews.get(review_id)
        if review is None:
            raise HTTPException(404, "Review not found or expired. Upload again to create a review.")
        return review

    def create(self, plan: TestPlan, rule: str, specification: dict | None = None) -> PlanReview:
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
            if specification is not None:
                self._specifications[review.review_id] = deepcopy(specification)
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
            review.approved_revision = None
            return review.model_copy(deep=True)

    def revision_inputs(self, review_id: str, revision: int):
        with self._lock:
            self._cleanup()
            review = self._get(review_id)
            if review.revision != revision:
                raise HTTPException(409, "Review changed. Fetch it again before revising.")
            if review_id not in self._specifications:
                raise HTTPException(409, "Original specification unavailable. Upload again.")
            if not any(question.answer is not None for question in review.questions):
                raise HTTPException(409, "Answer a current clarification question before revising.")
            return review.model_copy(deep=True), deepcopy(self._specifications[review_id])

    @staticmethod
    def _check_ready(review):
        # Answered questions still require regeneration and review of the revised plan.
        if review.questions or review.plan.clarification_questions or any(
            case.clarification_questions for case in review.plan.cases
        ):
            raise HTTPException(409, "Resolve clarification questions and revise the plan before approval.")
        if not review.plan.cases or any(not case.expected_behavior for case in review.plan.cases):
            raise HTTPException(409, "The plan needs test cases with expected behavior before approval.")

    def approve(self, review_id: str, submission: ApprovalRequest) -> PlanReview:
        with self._lock:
            self._cleanup()
            review = self._get(review_id)
            if submission.revision != review.revision:
                raise HTTPException(409, "Review changed. Fetch it again before approving.")
            self._check_ready(review)
            review.approved_revision = review.revision
            return review.model_copy(deep=True)

    def require_approved(self, review_id: str, revision: int) -> TestPlan:
        return self.approved_snapshot(review_id, revision).plan

    def approved_snapshot(self, review_id: str, revision: int) -> PlanReview:
        with self._lock:
            self._cleanup()
            review = self._get(review_id)
            if revision != review.revision or review.approved_revision != review.revision:
                raise HTTPException(409, "Explicit approval of the current plan is required before execution.")
            self._check_ready(review)
            return review.model_copy(deep=True)

    def select_target(self, review_id: str, revision: int, target_id: str):
        with self._lock:
            self._cleanup()
            review = self._get(review_id)
            if review.revision != revision:
                raise HTTPException(409, "Review changed. Refresh before changing the target.")
            review.target_id = target_id
            review.revision += 1
            review.approved_revision = None
            return review.model_copy(deep=True)

    def replace_plan(self, review_id: str, revision: int, plan: TestPlan) -> PlanReview:
        # Revalidate at the storage boundary, even for an already constructed model.
        plan = TestPlan.model_validate(plan.model_dump())
        with self._lock:
            self._cleanup()
            review = self._get(review_id)
            if review.revision != revision:
                raise HTTPException(409, "Review changed during generation. Fetch it again before revising.")
            questions = []
            for case_index, group in [(None, plan.clarification_questions)] + [
                (i, case.clarification_questions) for i, case in enumerate(plan.cases)
            ]:
                for question in group:
                    questions.append(ReviewQuestion(
                        question_id=str(uuid4()), case_index=case_index,
                        clarification=question.model_copy(deep=True),
                    ))
            review.clarification_history.extend(
                question.model_copy(deep=True) for question in review.questions if question.answer is not None
            )
            review.plan = plan
            review.questions = questions
            review.revision += 1
            review.approved_revision = None
            return review.model_copy(deep=True)
