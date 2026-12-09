
from fastapi import FastAPI, Depends
from fastapi.security import HTTPBearer

from pydantic import BaseModel, Field

from fastapi import HTTPException
from openai import APIConnectionError, APIStatusError, APITimeoutError, AuthenticationError, NotFoundError
from fastapi import File, Form, UploadFile
from fastapi.concurrency import run_in_threadpool
import json
import os
import secrets
from pathlib import Path
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from app.try_nemotron import analyze_rule
from app.try_nemotron import analyze_specification
from app.try_nemotron import InvalidPlanError
from app.plan_models import TestPlan
from app.reviews import AnswerSubmission, ApprovalRequest, PlanReview, ReviewStore, RevisionRequest
from app.execution import DisabledRunner, DispatchReceipt, dispatch_approved
from app.try_nemotron import ProviderConfigurationError
from app.http_runner import HttpRunner, ExecutionReport
from app.targets import configured_targets

app = FastAPI(title="QA Agent", description="Generate, review, approve and execute declarative API test plans using Nemotron through Nebius.",
              dependencies=[Depends(HTTPBearer(auto_error=False))])
app.state.review_store = ReviewStore()
app.state.runner = HttpRunner() if os.getenv("QA_RUNNER") == "http" else DisabledRunner()


@app.middleware("http")
async def protect_api(request, call_next):
    token = os.getenv("QA_ACCESS_TOKEN")
    protected = request.url.path.startswith(("/upload", "/rule", "/reviews", "/executions", "/targets", "/config"))
    if token and protected and not secrets.compare_digest(request.headers.get("authorization", ""), "Bearer " + token):
        return JSONResponse(status_code=401, content={"detail": "A valid application access token is required."})
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if protected:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/config")
def public_configuration():
    return {"planner": "nebius-nemotron", "runner": "http" if isinstance(app.state.runner, HttpRunner) else "disabled",
            "execution_scope": "Administrator-authorized origins; declarative HTTP assertions; trusted worker only."}


@app.get("/targets")
def targets():
    try:
        return [{"id": key, "origin": value} for key, value in configured_targets().items()]
    except ValueError as exc:
        raise HTTPException(503, "Administrator target configuration is invalid.") from exc


class TargetSelection(RevisionRequest):
    target_id: str = Field(min_length=1, max_length=100)


@app.post("/reviews/{review_id}/target", response_model=PlanReview)
def select_target(review_id: str, submission: TargetSelection):
    try:
        allowed = configured_targets()
    except ValueError as exc:
        raise HTTPException(503, "Administrator target configuration is invalid.") from exc
    if submission.target_id not in allowed:
        raise HTTPException(400, "Target is not in the administrator allowlist.")
    return app.state.review_store.select_target(review_id, submission.revision, submission.target_id)

class BusinessRuleEndpoint(BaseModel):
    rule: str = Field(min_length=1, max_length=10000)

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
async def upload_file(file: UploadFile = File(...), rule: str = Form(..., min_length=1, max_length=10000)):
    if not rule.strip():
        raise HTTPException(422, "Business rules must contain non-whitespace text.")
    content = await file.read(1024 * 1024 + 1)  # Read up to 1 MiB + 1 byte
    if len(content) > 1024 * 1024:
        raise HTTPException(status_code=413, detail="File size exceeds 1 MiB limit.")
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    
    try:
        specification = json.loads(content)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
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
            "planner": "nebius-nemotron"}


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


@app.get("/executions/{job_id}", response_model=ExecutionReport)
def execution_result(job_id: str):
    if not isinstance(app.state.runner, HttpRunner):
        raise HTTPException(404, "Execution results are unavailable while the runner is disabled.")
    return app.state.runner.get(job_id)


@app.get("/executions/{job_id}/artifact")
def execution_artifact(job_id: str):
    if not isinstance(app.state.runner, HttpRunner):
        raise HTTPException(404, "Execution artifact not found.")
    return Response(app.state.runner.artifact(job_id), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="approved-test-plan.json"'})


# Production serves the built React app from the same origin; API routes take precedence.
if os.getenv("QA_CORS_ORIGINS"):
    from fastapi.middleware.cors import CORSMiddleware
    app.add_middleware(CORSMiddleware,
        allow_origins=[origin.strip() for origin in os.environ["QA_CORS_ORIGINS"].split(",") if origin.strip()],
        allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])
frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if frontend_dist.is_dir():
    app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")
