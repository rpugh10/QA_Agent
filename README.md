# QA Agent

Generate structured API test plans from an OpenAPI specification and business rules using **NVIDIA Nemotron through Nebius Token Factory**. Review the proposed tests, answer clarification questions, and approve a specific plan revision before execution.

The application currently provides a **FastAPI backend with Swagger UI**. Live planning supports uploaded specifications; execution is limited to a bundled sample API and HTTP status assertions. React and cloud deployment are not implemented.

## Requirements

- Standard Windows Python **3.13** and PowerShell.
- A Nebius Token Factory API key and access to an NVIDIA Nemotron model for live planning.
- No API key is required for the offline sample workflow.

Run all commands below from the repository root.

## Install

Create the virtual environment if it does not already exist:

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

Stop the server with **Ctrl+C**. Reviews and results expire after one hour and disappear when the application restarts. Using `--reload` during development can reset that state whenever files change.

## Use live Nemotron planning

### 1. Configure Nebius

Copy the example configuration:

```powershell
Copy-Item backend/app/.env.example backend/app/.env
```

If `.env` already exists, edit it instead of overwriting it. Supply:

```dotenv
NEBIUS_API_KEY=your-token-factory-key
NEBIUS_BASE_URL=the-api-base-url-from-your-models-code-example
NEBIUS_MODEL=the-exact-nvidia-nemotron-model-id
```

Get the base URL and exact model ID from the selected model's API code example in Nebius Token Factory. The model catalog's browser URL is not the API base URL. Keep the key on the backend; never commit it or include it in requests to this application.

### 2. Start in live mode

Stop the existing server. In the server terminal:

```powershell
Remove-Item Env:QA_PLANNER -ErrorAction SilentlyContinue
$env:QA_RUNNER = "bundled-demo"
.\backend\.venv313\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Also remove `QA_PLANNER=demo` from `.env` if you added it there. **GET `/config`** should report `nebius-nemotron`. Live failures never trigger a silent switch to the offline planner.

To disable execution entirely, remove `QA_RUNNER` from both the terminal environment and `.env`, then restart. Approved execution requests will return **503** while the runner is disabled.

### 3. Upload your specification and rules

Use **POST `/upload`** with an OpenAPI 3.x JSON file and business rule. The upload limit is **1 MiB**. Basic checks require an OpenAPI version, nonblank `info.title` and `info.version`, and a `paths` object; this is not full OpenAPI validation. YAML uploads are not supported.

Live planning can make up to two billable model calls per generation, with a 60-second timeout per call and SDK retries disabled. `/health` and `/docs` do not require credentials; live operations with missing configuration return **503**.

### 4. Resolve clarification questions

Retrieve the review and inspect its `questions`. If questions exist, submit answers through **POST `/reviews/{review_id}/answers`**:

```json
{
  "revision": 1,
  "answers": [
    {
      "question_id": "copy-an-actual-question-id-from-this-review",
      "answer": "Your clarification of the requested behavior."
    }
  ]
}
```

The `review_id` belongs in the URL. Each `question_id` must come from that review's questions list. Use the current revision, and do not submit answers when the questions list is empty.

Saving answers increments the revision and clears approval. To incorporate them into a new plan, use **POST `/reviews/{review_id}/revise`** with the updated revision:

```json
{
  "revision": 2
}
```

Review the revised expectations and references. New questions receive new IDs. Repeat clarification as needed, then approve the current revision once no questions remain. Answered questions still block approval until they have been incorporated through revision.

Live planning can analyze your own specification, but **the local runner cannot execute against your API**. It only supports the bundled target described below.

## Execution scope and results

The runner interprets approved plan data in a separate process. It accepts only `GET /health` and `GET /broken-health` against the trusted bundled sample application, using ASGI requests rather than an external network target.

It rejects unsupported headers, request bodies, path/query parameters, setup instructions, unknown routes, missing expected status codes, and conflicting expected statuses without sending a request. It never evaluates model-generated Python or connects to user-supplied hosts.

| Result | Meaning |
| --- | --- |
| `passed` | The observed HTTP status matched the evaluated status assertions. |
| `api_defect` | The observed status differed from the expected status. |
| `unsupported` | The case falls outside the runner's supported subset; no request was sent. |
| Job status `runner_error` | The worker failed or timed out; no API defect is inferred. |

Dispatch returns **202** after the bounded worker finishes. This is currently synchronous, not a background queue. A job status of `completed` means the checks finished, not that they all passed.

## Troubleshooting

| Response or symptom | What to check |
| --- | --- |
| 400 on upload | Valid JSON and the required OpenAPI fields. In offline mode, use the exact sample and rule. |
| 400 when answering | Copy a question ID from the same review, not the review ID. Avoid duplicate question IDs. |
| 404 on review/results | IDs may be incorrect, expired, or lost after a server restart. |
| 409 | Read `detail`: the revision may be stale, approval missing, or questions unresolved. Retrieve the review again. |
| 413 | The upload or execution plan exceeds a size/count limit. |
| 422 | Check request JSON, required fields, and field types. Approval requires the boolean `true`. |
| 429 on execution | Two workers are already running; retry later. |
| 502 or 504 during planning | Provider request or output validation failed, or the model timed out. |
| 503 | Check whether live credentials are configured, the runner is enabled, or temporary storage is full. |
| Python cannot find a package | Install and run using `backend/.venv313/Scripts/python.exe`. |

## API reference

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
| `backend/app/execution.py` | Approval-checked dispatch. |
| `backend/app/demo_runner.py` | Bounded local worker and result storage. |
| `backend/app/demo_worker.py` | Trusted interpreter for supported checks. |
| `backend/app/demo_target.py` | Bundled application under test. |
| `backend/demo/openapi.json` | Sample API contract. |
| `tests/` | Automated application and worker tests. |
| `docs/milestones/` | Development roadmap and scope. |
| `docs/Explanation_For_Milestone4/` | Review, revision, approval, and dispatch decisions. |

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
