# QA Agent

Generate structured API test plans from an OpenAPI specification and business rules using **NVIDIA Nemotron through Nebius Token Factory**. Review the proposed tests, answer clarification questions, and approve a specific plan revision before execution.

The interview MVP includes a bounded local execution demo with real pass/fail evidence. It is a backend application: **Swagger UI is the interface; React and cloud deployment are not implemented yet.**

## What works

- OpenAPI JSON uploads with size and basic structure validation.
- Live Nemotron planning, strict Pydantic output validation, and bounded regeneration attempts.
- Temporary reviews, clarification answers, revision conflict detection, and explicit approval.
- Approval-checked dispatch of the exact stored plan revision.
- Opt-in bundled demo runner: separate-process requests against a trusted demo API, status assertions, and evidence reports.
- Explicit offline fixture planning for repeatable rehearsals without API charges.

**Scope:** the local runner only accepts `GET /health` and `GET /broken-health` against its bundled target. It never executes model-generated Python or connects to user-supplied hosts. A reported pass covers HTTP status assertions only, not natural-language expectations or response-body correctness. Unsupported cases are marked `unsupported`, not passed.

## Quick start: repeatable interview demo

Use Windows PowerShell from the repository root. Install standard Windows Python **3.13**; avoid the unrelated MSYS2 interpreter. If the existing `.venv313` works, keep it.

```powershell
py -3.13 -m venv backend/.venv313
```

Install dependencies using that environment:

```powershell
.\backend\.venv313\Scripts\python.exe -m pip install -r requirements.txt
```

These commands use the environment directly; activation is optional.

## Try the application without an API key

### 1. Start the server

```powershell
$env:QA_PLANNER = "demo"
$env:QA_RUNNER = "bundled-demo"
.\backend\.venv313\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Open **[Swagger UI](http://127.0.0.1:8000/docs)**. Each endpoint has a **Try it out** button. Use **GET `/config`** to confirm that the planner is `offline-demo` and the runner is `bundled-demo`.

Offline planning uses a deterministic sample plan, not a model call. It accepts only the supplied sample specification and exact business rule below.

### 2. Upload the sample

Expand **POST `/upload`**, click **Try it out**, and enter:

| Field | Value |
| --- | --- |
| `file` | Choose `backend/demo/openapi.json`. |
| `rule` | `All documented GET endpoints must return HTTP 200.` |

Click **Execute**. The response contains a `review_id`, the structured `plan`, and the planner mode.

### 3. Review the plan

Copy `review_id` into **GET `/reviews/{review_id}`**. Inspect the cases, expected behavior, supporting requirement references, and current `revision`.

The sample proposes two checks: `GET /health` and `GET /broken-health`, both expecting HTTP 200. Its questions list is empty, so no clarification is needed.

### 4. Approve the current revision

Use **POST `/reviews/{review_id}/approve`** with the same review ID and this request body:

```json
{
  "revision": 1,
  "approve": true
}
```

Use the actual current revision if it differs from `1`. Successful approval sets `approved_revision` to that revision. Trying to execute before approval returns **409**.

### 5. Execute the approved checks

Use **POST `/reviews/{review_id}/execute`**:

```json
{
  "revision": 1
}
```

Copy `job_id` from the receipt. Then use **GET `/executions/{job_id}`** to retrieve the results.

Expected summary for the unchanged sample:

```json
{
  "passed": 1,
  "api_defect": 1,
  "unsupported": 0
}
```

The sample's `/broken-health` deliberately returns **503** even though its contract requires **200**. Its failed assertion demonstrates defect detection. The results include each request, expected status, actual status, and response body.

A pass covers only the evaluated HTTP status assertions. Natural-language expectations and response-body correctness are not evaluated. Unsupported cases are reported as `unsupported`, never passed.

Stop the server with **Ctrl+C**. Reviews and results expire after one hour and are lost on restart. Avoid `--reload` during the interview because saving files can discard temporary state.

### Do it manually in Swagger

1. POST `/upload`: choose `backend/demo/openapi.json` and enter exactly `All documented GET endpoints must return HTTP 200.`
2. Copy `review_id`; GET `/reviews/{review_id}` and inspect the plan.
3. POST `/reviews/{review_id}/execute` with `{"revision":1}` before approval: expect **409**.
4. POST `/reviews/{review_id}/approve` with `{"revision":1,"approve":true}`.
5. POST `/reviews/{review_id}/execute` with `{"revision":1}`. Copy `job_id`.
6. GET `/executions/{job_id}` to inspect the evidence and summary.

Use the actual current revision if it differs from 1. In demo mode, only the supplied fixture and exact rule are accepted. Answer/revision flows are available with the live planner; the offline fixture has no clarification questions.

## Live Nebius / Nemotron planning

Copy `backend/app/.env.example` to `backend/app/.env` and fill in your Token Factory key, the API `base_url`, and exact NVIDIA Nemotron model ID from the selected model's API code example. The catalog browser URL is not the API URL. Never commit or print the key.

In the server terminal, remove offline mode and restart:

```powershell
Remove-Item Env:QA_PLANNER -ErrorAction SilentlyContinue
$env:QA_RUNNER = "bundled-demo"
.\backend\.venv313\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Remove any `QA_PLANNER=demo` entry from `.env` as well if you added one. The standard planner is always Nebius; there is no silent fallback when it fails.

Use Swagger with your specification and rules, or run the interview script with `--live` to allow billable planning for the bundled fixture. Review output carefully. If questions remain, answer them through `/answers`, call `/revise`, inspect the new plan, and approve its current revision. Only the bundled runner's supported subset can execute.

Each generation can make up to two model requests, with a 60-second timeout per call and SDK retries disabled. `/health` and `/docs` work without credentials; a live request with missing configuration returns **503**. To keep all execution disabled, remove `QA_RUNNER` and restart.

## API overview

| Endpoint | Purpose |
| --- | --- |
| GET `/health` | Backend health check. |
| GET `/config` | Public planner mode and execution scope; no credentials. |
| POST `/upload` | Validate a specification and generate a plan. |
| POST `/rule` | Standalone business-rule analysis using the live provider. |
| GET `/reviews/{review_id}` | Read the plan, revision, questions, and approval. |
| POST `/reviews/{review_id}/answers` | Save clarification answers and invalidate approval. |
| POST `/reviews/{review_id}/revise` | Generate a validated revision and invalidate approval. |
| POST `/reviews/{review_id}/approve` | Approve the current revision when no questions remain. |
| POST `/reviews/{review_id}/execute` | Check approval and dispatch the exact plan snapshot. |
| GET `/executions/{job_id}` | Read bundled-runner results and evidence. |

## Limits and deployment status

- **Input:** 1 MiB uploads; at most 20 cases and 256 KiB per execution plan.
- **Workers:** two concurrent processes, a 15-second timeout, and 1 MiB accepted output. The output limit is checked after capture.
- **Storage:** up to 100 reviews and 100 result records with one-hour expiry and lazy cleanup.
- **State:** in memory within one backend process. No persistent history, database, or multi-worker shared storage.
- **Access:** no authentication or ownership checks. Review IDs are not authentication; bind locally and do not expose the application as a shared service.
- **Isolation:** the subprocess is not an OS security sandbox and has no hard memory/CPU quota. It runs only trusted interpreter and target code.
- **Future work:** arbitrary authorized API targets, stronger isolation, generated test programs, React, and cloud deployment.

Do not submit secrets in specifications, rules, plans, or answers. Hackathon execution-platform eligibility remains unverified.

## Run the tests

```powershell
.\backend\.venv313\Scripts\python.exe -m pytest tests/ -q
```

Provider tests mock model responses and incur no API charges. The local execution integration test starts a real worker subprocess and verifies actual passing and failing status assertions.

## Project structure

| Location | Responsibility |
| --- | --- |
| `backend/app/main.py` | HTTP endpoints and orchestration. |
| `backend/app/plan_models.py` | Strict proposed-plan contracts. |
| `backend/app/reviews.py` | Temporary review, revision, and approval state. |
| `backend/app/try_nemotron.py` | Nebius client and structured generation. |
| `backend/app/execution.py` | Approval-checked dispatch boundary. |
| `backend/app/demo_runner.py`, `demo_worker.py`, `demo_target.py` | Bounded execution adapter, trusted interpreter, and test target. |
| `backend/demo/openapi.json` | Deliberately small demo contract. |
| `backend/demo_interview.py` | Interactive HTTP demonstration. |
| `tests/` | Validation, provider, review, approval, dispatch and demo tests. |
| `docs/Interview_MVP.md` | Implementation decisions, verification, and interview discussion. |
| `docs/milestones/` | Broader roadmap and remaining work. |

## Interview explanation

"I use Nemotron to propose structured API tests, validate those proposals with Pydantic, and require approval of the exact plan revision. A constrained interpreter executes the supported declarative checks against a bundled demo API in a separate process and reports actual evidence. I deliberately separated this local MVP from arbitrary generated-code execution and cloud deployment, which need stronger isolation and platform verification."

## License 
Copyright (c) 2026 Ryan Pugh

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Contact 
Email- rpugh55@yahoo.com \
LinkedIn - https://www.linkedin.com/in/ryan-pugh-7a5a4435b/ \
Project Link - https://github.com/rpugh10/QA_Agent
