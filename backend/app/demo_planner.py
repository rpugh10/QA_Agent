"""Explicitly offline fixture planner, not an LLM or a substitute provider."""

import json
from pathlib import Path

from fastapi import HTTPException

from app.plan_models import TestPlan

DEMO_RULE = "All documented GET endpoints must return HTTP 200."
DEMO_SPEC = Path(__file__).resolve().parents[1] / "demo" / "openapi.json"


def plan_demo(specification, rule):
    if specification != json.loads(DEMO_SPEC.read_text(encoding="utf-8")) or rule.strip() != DEMO_RULE:
        raise HTTPException(400, "Offline demo accepts only backend/demo/openapi.json and the documented demo rule.")
    return TestPlan(cases=[{
        "name": f"GET {path} returns 200",
        "requirement_references": [f"paths.{path}.get.responses.200", DEMO_RULE],
        "request": {"method": "GET", "path": path}, "setup_requirements": [],
        "expected_behavior": [{"description": "HTTP status equals 200",
                               "requirement_reference": f"paths.{path}.get.responses.200", "status_code": 200}],
        "clarification_questions": [],
    } for path in specification["paths"]], clarification_questions=[])
