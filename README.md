# QA Agent

Turn an OpenAPI specification and business rules into a structured test plan using **NVIDIA Nemotron through Nebius Token Factory**. Review the proposal, resolve questions, choose an authorized API target, approve the exact revision, and execute declarative HTTP tests with traceable evidence.

The standalone application includes a **React workspace**, **FastAPI backend**, and a **bounded trusted test interpreter**. It does not execute arbitrary model-generated Python. Hackathon eligibility is unverified; this release targets standalone use.

## Requirements

- Standard Python **3.13** and Node.js **24** for local development.
- A Nebius Token Factory key and access to an NVIDIA Nemotron model.
- An API you are authorized to test. Use a disposable test environment for writes.
- Alternatively, Docker with Compose for the packaged deployment.

Commands below use Windows PowerShell from the repository root. Existing `.venv313` environments can be reused.

## Local setup

```powershell
# Create only if the environment does not already exist:
py -3.13 -m venv backend/.venv313
.\backend\.venv313\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
```

Copy `backend/app/.env.example` to `backend/app/.env` if it does not already exist. Configure:

```dotenv
NEBIUS_API_KEY=your-token-factory-key
NEBIUS_BASE_URL=the-inference-base-url-from-the-selected-models-code-example
NEBIUS_MODEL=the-exact-nvidia-nemotron-model-id
QA_RUNNER=http
QA_TARGETS={"staging":"https://your-authorized-api.example"}
QA_ALLOW_PRIVATE_TARGETS=0
QA_ACCESS_TOKEN=your-long-random-application-access-token
```

Use the model's API example in Nebius Token Factory to obtain the base URL and exact model ID. The catalog webpage is not the API URL. There is no offline model replacement or silent provider fallback.

`QA_ACCESS_TOKEN` protects the application's API. It is different from the Nebius key. Enter only the application token in the frontend. Keep both secrets out of Git. Generate a random application token locally with `python -c "import secrets; print(secrets.token_urlsafe(32))"` using your intended interpreter.

`QA_TARGETS` is an administrator-managed object mapping target IDs to **origins**, with no paths, credentials, query strings or fragments. The browser can select an ID but cannot supply an arbitrary destination. For a private or loopback test API, explicitly set `QA_ALLOW_PRIVATE_TARGETS=1`. Link-local, multicast, unspecified and several known metadata addresses are always rejected. Configure only systems you are authorized to test. Optional credentials use QA_TARGET_AUTH={"staging":{"Authorization":"Bearer your-test-token"}} in the backend environment. Never place target credentials in model-visible rules or plan headers.

### Start the backend and frontend

Terminal 1:

```powershell
.\backend\.venv313\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Terminal 2:

```powershell
npm.cmd --prefix frontend run dev
```

Open **http://127.0.0.1:5173**. The Vite proxy forwards API calls to port 8000. Swagger remains available at **http://127.0.0.1:8000/docs**; use its Authorize button with the application token if configured.

For a single production-style local server, build the frontend first:

```powershell
npm.cmd --prefix frontend run build
.\backend\.venv313\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

The built React app is then served at **http://127.0.0.1:8000**. Start the backend after the build so it finds the static files. Use one backend worker: temporary state is not shared across processes. Saving code with `--reload` can erase reviews and results.

## Using the workspace

1. **Connect.** Enter the application access token if configured. It stays in page memory rather than browser storage.
2. **Specify.** Upload OpenAPI 3.x JSON, up to 1 MiB, and enter your business rules. Generation uses live Nebius inference and may make up to two billable model requests.
3. **Review.** Inspect proposed requests, executable assertions, requirement references and setup/cleanup steps. Pydantic checks structure, not the truth of model reasoning.
4. **Clarify.** Answer questions, save, and request revision. Review the regenerated plan; unresolved questions block approval.
5. **Choose a target.** Select an administrator-configured environment. Changing the target increments the revision and invalidates any approval.
6. **Approve.** Confirm you reviewed the current revision and have permission to execute its requests. Writes can change target data.
7. **Execute.** The server checks approval and passes the exact approved plan and target to the worker.
8. **Inspect evidence.** Read per-phase assertions and outcomes. Download the evidence JSON and approved declarative test artifact.

To resume a review, enter its ID in the workspace. Review and execution IDs expire after one hour and are lost on backend restart.

## What the tests can express

Each expectation can contain an HTTP `status_code` and/or JSON-pointer assertions:

```json
{
  "description": "The inventory item is active",
  "requirement_reference": "Supplied inventory rule",
  "status_code": 200,
  "json_assertions": [
    {"pointer": "/active", "operator": "equals", "value": true},
    {"pointer": "/id", "operator": "exists"}
  ]
}
```

Supported operators are `equals`, `exists` and `not_exists`. An empty pointer selects the whole JSON document. Standard JSON-pointer escaping uses `~1` for `/` and `~0` for `~`. Invalid/non-JSON responses fail JSON assertions, including absence assertions. Boolean values are distinct from numbers.

Cases can declare `setup_steps`, `verification_steps` and `cleanup_steps`. Each step contains a request and expected behavior. Verification requests can check state after a write. Prose-only setup requirements without executable steps produce `setup_required`; the runner does not invent fixtures. Cleanup runs in a `finally` phase, but forced termination may prevent it. Review the evidence and reset target state manually after timeouts or infrastructure failures.

The executable artifact is structured JSON interpreted by trusted codeâ€”not a generated Python program. Natural-language descriptions and arbitrary business logic are not executed. Unknown expectations need clarification or are reported as unsupported.

## Execution boundaries

- Only configured HTTP(S) origins can be selected. DNS addresses are validated and TCP connections are pinned; HTTPS still verifies the original hostname.
- Redirects are never followed. Requests cannot override Host or supply arbitrary headers; only Accept and Content-Type are supported. For authenticated targets, configure QA_TARGET_AUTH with per-target Authorization or X-API-Key headers. These are injected only by the backend, sent only to the selected pinned origin, and omitted from model input, reports and artifacts.
- Supported methods: GET, POST, PUT, PATCH, DELETE, HEAD and OPTIONS. TRACE is not executed.
- The worker is a fixed trusted script launched without a shell or provider credentials, using Python isolated mode. No `eval`, model imports or generated source are accepted.
- Limits: 20 cases, 50 total HTTP steps, 200 KB serialized plan, two active workers, 5-second socket timeout, 60-second worker deadline, and 64 KiB response parsing per request.
- Unix workers also apply CPU/address-space/core-dump limits. Windows does not apply these Unix resource controls. A subprocess is not an OS security sandbox for arbitrary code.
- Worker output above 1 MiB is rejected after capture. Result count is capped at 100 with lazy one-hour expiry; this is not a streaming output cap or persistent database.
- Submission is idempotent for the same review revision and target: repeated calls return the existing job receipt rather than replaying writes. To rerun, create and approve a new revision/review.

Execution is synchronous inside a backend worker thread. A 202 receipt is returned after this adapter finishes; a duplicate submission can observe a still-running existing job. Inspect the result status. Changes after handoff do not cancel a previously approved snapshot.

## Understanding outcomes

| Outcome | Meaning |
| --- | --- |
| `passed` | All declared executable checks in the case succeeded. Prose is not independently verified. |
| `api_defect` | An actual response violated a declared executable expectation. |
| `unsupported` | Request or assertion is outside the supported subset; no request was made for that step. |
| `blocked` | A redirect was refused. |
| `setup_required` / `setup_error` | Missing executable fixtures or a failed prerequisite. |
| `cleanup_error` | Cleanup failed; manual reset may be required. |
| `connection_error` / `execution_error` | Request infrastructure or response-size failure; not automatically an API defect. |
| Job status `runner_error` | Worker failed or exceeded its deadline; no passing evidence is invented. |

Reports retain requirement references, request metadata, phases, expected/actual statuses and assertion results. Raw response bodies, request bodies, query values, headers and JSON assertion values are omitted from evidence to reduce sensitive-data exposure. The downloadable approved artifact contains the submitted request data; protect it accordingly. Do not place secrets in rules or source references.

## API reference

| Endpoint | Purpose |
| --- | --- |
| GET `/health` | Public backend health. |
| GET `/config` | Planner and runner scope. |
| GET `/targets` | Configured target IDs and origins. |
| POST `/upload` | Validate a specification and generate a plan. |
| POST `/rule` | Standalone business-rule analysis. |
| GET `/reviews/{id}` | Retrieve plan, questions, target and approval state. |
| POST `/reviews/{id}/answers` | Save clarification answers at the current revision. |
| POST `/reviews/{id}/revise` | Generate and validate a revised plan. |
| POST `/reviews/{id}/target` | Select an allowlisted target; invalidates approval. |
| POST `/reviews/{id}/approve` | Explicitly approve the exact current revision. |
| POST `/reviews/{id}/execute` | Dispatch an approved snapshot. |
| GET `/executions/{id}` | Retrieve actual execution evidence. |
| GET `/executions/{id}/artifact` | Download the approved declarative tests. |

Review operations require the current `revision`. Approval requires `{"revision":3,"approve":true}` with your actual revision. Target selection uses `{"revision":2,"target_id":"staging"}`. Answer submission uses actual question IDs, not the review ID. See Swagger for complete schemas.

## Deployment

After configuring `.env`, on a Docker host:

```powershell
docker compose up --build -d
```

Compose binds to localhost, runs as non-root, drops capabilities, disallows privilege escalation, uses a read-only filesystem and bounded temporary space, and limits container memory, CPU and processes. Credentials enter through environment variables and are excluded from the image. Use an HTTPS reverse proxy, set a strong application token and configure authorized target egress before exposing a hosted service. A remote host needs its own `.env`; the repository does not contain secrets.

The GitHub Actions workflow tests Windows/Ubuntu on Python 3.12/3.13, tests and builds React, and publishes a GHCR image on successful main-branch pushes. Image publication is not automatic deployment to your server. No cloud account or host was supplied, so hosted deployment is not verified. Docker is not installed on the development machine used for this change; the image build must be validated on a Docker host or in CI.

This is a single trusted workspace protected by an optional shared application token, not a multi-tenant account system. Configure the token before any non-local exposure. Multi-user ownership, shared state and durable storage remain outside this standalone release. One process and one-hour temporary state are intentional.

For a frontend on a separate origin, build with `VITE_API_URL` and explicitly configure `QA_CORS_ORIGINS` on the backend. The normal production build and Vite proxy use one origin and need no CORS exceptions.

## Verification

```powershell
.\backend\.venv313\Scripts\python.exe -m pytest tests/ -q
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

Provider tests mock inference; a separate manual smoke command makes a real, potentially billable request:

```powershell
.\backend\.venv313\Scripts\python.exe backend/smoke_nemotron.py
```

Execution integration tests use a real temporary HTTP server and worker subprocess, including state change, follow-up verification, cleanup, assertion mismatch, redirect refusal and idempotency. React interaction tests cover upload through approval and evidence using mocked API responses. These are not visual browser tests.

## Troubleshooting

- **401:** supply the application token, not the Nebius key.
- **400/413/422:** check file size, JSON/OpenAPI fields, request types or target policy. Basic OpenAPI checks are not full schema/reference validation.
- **404:** review/result may have expired or been lost after restart.
- **409:** refresh the review; its revision, target, questions or approval may have changed.
- **429/503:** concurrency/storage limit, missing configuration, or disabled runner.
- **502/504:** provider/output validation failure or timeout. Invalid output gets one fresh attempt, then a controlled error.
- **Runner error:** inspect the report and reset fixtures before a new run if state may have changed.

See [completion decisions](docs/Completion_Decisions.md) and [milestone status](docs/milestones/README.md) for design tradeoffs and remaining deployment verification.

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
