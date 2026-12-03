"""Trusted declarative interpreter in a subprocess. Never evaluates generated code."""

import json
from pathlib import Path
import sys

# -I excludes environment/import paths. Add only the repository's trusted backend.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient
from app.demo_target import app
from app.plan_models import TestPlan


def execute(plan):
    results = []
    with TestClient(app, follow_redirects=False) as client:
        for case in plan.cases:
            request = case.request
            result = {"name": case.name, "requirement_references": case.requirement_references,
                      "setup": "Fresh stateless bundled demo application; no external fixtures.",
                      "request": request.model_dump(), "expected": [e.model_dump() for e in case.expected_behavior],
                      "outcome": "unsupported", "actual_status": None, "response_body": None,
                      "coverage": "HTTP status assertions only; natural-language and body assertions are not evaluated."}
            # Exact fixed routes; no URLs, headers, credentials, query strings or setup instructions.
            if (request.method != "GET" or request.path not in {"/health", "/broken-health"}
                    or request.path_parameters or request.query_parameters or request.headers
                    or request.body is not None or case.setup_requirements
                    or case.clarification_questions or not case.expected_behavior
                    or any(e.status_code is None for e in case.expected_behavior)):
                result["reason"] = "Outside the supported bundled-demo request/assertion subset. No request sent."
            else:
                statuses = {e.status_code for e in case.expected_behavior}
                if len(statuses) != 1:
                    result["reason"] = "Conflicting expected status codes. No request sent."
                else:
                    response = client.get(request.path)
                    result.update(actual_status=response.status_code, response_body=response.json(),
                                  outcome="passed" if response.status_code in statuses else "api_defect",
                                  reason="Compared actual HTTP status with the declared expected status.")
            results.append(result)
    return results


if __name__ == "__main__":
    payload = sys.stdin.buffer.read(262145)
    if len(payload) > 262144:
        raise ValueError("Plan too large")
    plan = TestPlan.model_validate_json(payload)
    if len(plan.cases) > 20 or plan.clarification_questions:
        raise ValueError("Unsupported plan")
    print(json.dumps(execute(plan)))
