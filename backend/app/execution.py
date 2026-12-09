"""Approval-checked dispatch boundary; no code execution platform is selected."""

from typing import Literal, Protocol

from fastapi import HTTPException

from app.plan_models import PlanModel, TestPlan
from app.reviews import ReviewStore


class ApprovedJob(PlanModel):
    review_id: str
    revision: int
    plan: TestPlan
    target_id: str | None = None


class DispatchReceipt(PlanModel):
    job_id: str
    review_id: str
    revision: int
    status: Literal["accepted"] = "accepted"


class Runner(Protocol):
    def submit(self, job: ApprovedJob) -> DispatchReceipt:
        """Accept this exact snapshot, never refetch a newer plan."""
        ...


class DisabledRunner:
    def submit(self, job: ApprovedJob) -> DispatchReceipt:
        raise HTTPException(503, "Test execution is not configured. No tests were dispatched.")


def dispatch_approved(store: ReviewStore, runner: Runner, review_id: str, revision: int):
    # The runner sees only the snapshot checked by the server, never client plan data.
    snapshot = store.approved_snapshot(review_id, revision)
    return runner.submit(ApprovedJob(review_id=review_id, revision=revision, plan=snapshot.plan, target_id=snapshot.target_id))
