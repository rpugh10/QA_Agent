
from fastapi import FastAPI

from pydantic import BaseModel, Field

from fastapi import HTTPException
from openai import APIConnectionError, APIStatusError, APITimeoutError, AuthenticationError, NotFoundError
from fastapi import File, Form, UploadFile
from fastapi.concurrency import run_in_threadpool
import json
import os

from app.try_nemotron import analyze_rule
from app.try_nemotron import analyze_specification
from app.try_nemotron import InvalidPlanError
from app.plan_models import TestPlan
from app.reviews import AnswerSubmission, ApprovalRequest, PlanReview, ReviewStore, RevisionRequest
from app.execution import DisabledRunner, DispatchReceipt, dispatch_approved
from app.demo_runner import BundledDemoRunner, DemoResult
from app.demo_planner import plan_demo
from app.try_nemotron import ProviderConfigurationError

app = FastAPI(title="QA Agent", description="Generate, review, approve and evaluate API test plans. Local demo execution is opt-in.")
app.state.review_store = ReviewStore()
app.state.runner = BundledDemoRunner() if os.getenv("QA_RUNNER") == "bundled-demo" else DisabledRunner()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/config")
def public_configuration():
    return {"planner": "offline-demo" if os.getenv("QA_PLANNER") == "demo" else "nebius-nemotron",
            "runner": "bundled-demo" if isinstance(app.state.runner, BundledDemoRunner) else "disabled",
            "execution_scope": "Bundled read-only demo routes; HTTP status checks only."}

class BusinessRuleEndpoint(BaseModel):
    rule: str = Field(min_length=1)

@app.post("/rule")
def create_rule(item: BusinessRuleEndpoint):
    try:
        answer = analyze_rule(item.rule)
    except APITimeoutError as exc:
        raise HTTPException(status_code=504, detail="Request to the model timed out.") from exc
    except AuthenticationError as exc:
        raise HTTPException(status_code=502, detail="Invalid API key.") from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=502, detail="Model not found.") from exc
    except ProviderConfigurationError as exc:
        raise HTTPException(503, "Nebius is not configured. See README setup instructions.") from exc
    return {"answer": answer}

class UploadResponse(BaseModel):
    review_id: str
    filename: str | None
    size_bytes: int
    rule: str
    plan: TestPlan
    planner: str


@app.post("/upload", response_model=UploadResponse)
async def upload_file(file: UploadFile = File(...), rule: str = Form(..., min_length=1)):
    content = await file.read(1024 * 1024 + 1)  # Read up to 1 MiB + 1 byte
    if len(content) > 1024 * 1024:
        raise HTTPException(status_code=413, detail="File size exceeds 1 MiB limit.")
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    
    try:
        specification = json.loads(content)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid JSON.") from exc
    if not isinstance(specification, dict):
        raise HTTPException(status_code=400,detail="The specification must be a JSON object."
        )
    
    openapi_version = specification.get("openapi")
    if not isinstance(openapi_version, str) or not openapi_version.startswith("3."):
        raise HTTPException(
            status_code=400,
            detail="The specification must declare an OpenAPI 3.x version in 'openapi'."
        )
    
    info = specification.get("info")
    if not isinstance(info, dict):
        raise HTTPException(status_code=400, detail="The specification's 'info' must be a JSON object.")
    for field in ("title", "version"):
        value = info.get(field)
        if not isinstance(value, str) or not value.strip():
            raise HTTPException(
                status_code=400,
                detail=f"The specification's 'info.{field}' must be a nonempty string."
            )
    if not isinstance(specification.get("paths"), dict):
        raise HTTPException(status_code=400, detail="The specification's 'paths' must be a JSON object.")

    try:
        if os.getenv("QA_PLANNER") == "demo":
            plan = plan_demo(specification, rule)
        else:
            plan = await run_in_threadpool(analyze_specification, specification, rule)
    except ProviderConfigurationError as exc:
        raise HTTPException(503, "Nebius is not configured. See README setup instructions.") from exc
    except InvalidPlanError as exc:
        raise HTTPException(status_code=502, detail="The model did not return a valid test plan after 2 attempts.") from exc
    except APITimeoutError as exc:
        raise HTTPException(status_code=504, detail="Request to the model timed out.") from exc
    except AuthenticationError as exc:
        raise HTTPException(status_code=502, detail="Invalid API key.") from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=502, detail="Model not found.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="No answer received from the model.") from exc
    except APIConnectionError as exc:
        raise HTTPException(status_code=502, detail="Could not connect to the model provider.") from exc
    except APIStatusError as exc:
        raise HTTPException(status_code=502, detail="The model provider could not complete the request.") from exc

    review = app.state.review_store.create(plan, rule, specification)
    return {"filename": file.filename, "size_bytes": len(content), "rule": rule,
            "plan": plan, "review_id": review.review_id,
            "planner": "offline-demo" if os.getenv("QA_PLANNER") == "demo" else "nebius-nemotron"}


@app.get("/reviews/{review_id}", response_model=PlanReview)
def get_review(review_id: str):
    return app.state.review_store.get(review_id)


@app.post("/reviews/{review_id}/answers", response_model=PlanReview)
def answer_questions(review_id: str, submission: AnswerSubmission):
    return app.state.review_store.answer(review_id, submission)


@app.post("/reviews/{review_id}/revise", response_model=PlanReview)
def revise_plan(review_id: str, submission: RevisionRequest):
    store = app.state.review_store
    review, specification = store.revision_inputs(review_id, submission.revision)
    context = {
        "current_plan": review.plan.model_dump(),
        "clarifications": [question.model_dump() for question in
                           review.clarification_history + review.questions],
    }
    try:
        if os.getenv("QA_PLANNER") == "demo":
            raise HTTPException(409, "Offline fixture planning does not perform model revisions. Use live Nebius mode.")
        plan = analyze_specification(specification, review.rule, review_context=context)
    except ProviderConfigurationError as exc:
        raise HTTPException(503, "Nebius is not configured. See README setup instructions.") from exc
    except InvalidPlanError as exc:
        raise HTTPException(502, "The model did not return a valid revised plan after 2 attempts.") from exc
    except APITimeoutError as exc:
        raise HTTPException(504, "Request to the model timed out.") from exc
    except APIConnectionError as exc:
        raise HTTPException(502, "Could not connect to the model provider.") from exc
    except APIStatusError as exc:
        raise HTTPException(502, "The model provider could not complete the request.") from exc
    return store.replace_plan(review_id, submission.revision, plan)


@app.post("/reviews/{review_id}/approve", response_model=PlanReview)
def approve_plan(review_id: str, submission: ApprovalRequest):
    return app.state.review_store.approve(review_id, submission)


@app.post("/reviews/{review_id}/execute", response_model=DispatchReceipt, status_code=202)
def execute_plan(review_id: str, submission: RevisionRequest):
    return dispatch_approved(app.state.review_store, app.state.runner, review_id, submission.revision)


@app.get("/executions/{job_id}", response_model=DemoResult)
def execution_result(job_id: str):
    if not isinstance(app.state.runner, BundledDemoRunner):
        raise HTTPException(404, "Demo execution results are unavailable while the runner is disabled.")
    return app.state.runner.get(job_id)





