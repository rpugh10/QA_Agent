import json
import subprocess
from unittest.mock import Mock

import pytest


def test_real_subprocess_end_to_end(client, monkeypatch):
    from app import main
    from app.demo_planner import DEMO_RULE, DEMO_SPEC
    from app.demo_runner import BundledDemoRunner
    monkeypatch.setenv("QA_PLANNER", "demo")
    main.app.state.runner = BundledDemoRunner()
    response = client.post("/upload", files={"file": ("demo.json", DEMO_SPEC.read_bytes(), "application/json")},
                           data={"rule": DEMO_RULE})
    assert response.status_code == 200
    assert response.json()["planner"] == "offline-demo"
    review_id = response.json()["review_id"]
    url = f"/reviews/{review_id}"
    assert client.post(url + "/execute", json={"revision": 1}).status_code == 409
    assert client.post(url + "/approve", json={"revision": 1, "approve": True}).status_code == 200
    receipt = client.post(url + "/execute", json={"revision": 1})
    assert receipt.status_code == 202
    result = client.get("/executions/" + receipt.json()["job_id"])
    assert result.status_code == 200
    report = result.json()
    assert report["status"] == "completed", report
    assert report["summary"] == {"passed": 1, "api_defect": 1, "unsupported": 0}
    assert report["results"][1]["actual_status"] == 503
    assert report["results"][1]["expected"][0]["status_code"] == 200
    assert client.get("/executions/missing").status_code == 404


def test_offline_never_accepts_unrelated_spec(client, monkeypatch):
    from app.demo_planner import DEMO_RULE
    monkeypatch.setenv("QA_PLANNER", "demo")
    response = client.post("/upload", files={"file": ("x.json",
        b'{"openapi":"3.0.3","info":{"title":"Other","version":"1"},"paths":{}}')},
        data={"rule": DEMO_RULE})
    assert response.status_code == 400


def test_live_missing_configuration_is_clear(client, monkeypatch):
    from app import main, try_nemotron
    from app.demo_planner import DEMO_RULE, DEMO_SPEC
    monkeypatch.setattr(main, "analyze_specification", try_nemotron.analyze_specification)
    monkeypatch.delenv("NEBIUS_API_KEY")
    response = client.post("/upload", files={"file": ("demo.json", DEMO_SPEC.read_bytes())}, data={"rule": DEMO_RULE})
    assert response.status_code == 503
    assert "not configured" in response.json()["detail"]


def test_worker_rejects_targets_and_unsupported_expectations():
    from app.demo_planner import DEMO_SPEC, DEMO_RULE, plan_demo
    from app.demo_worker import execute
    plan = plan_demo(json.loads(DEMO_SPEC.read_text()), DEMO_RULE)
    plan.cases[0].request.path = "http://169.254.169.254/"
    plan.cases[1].expected_behavior[0].status_code = None
    results = execute(plan)
    assert all(result["outcome"] == "unsupported" and result["actual_status"] is None for result in results)


def test_worker_timeout_is_runner_error(monkeypatch):
    from app.demo_runner import BundledDemoRunner
    from app.demo_planner import DEMO_SPEC, DEMO_RULE, plan_demo
    from app.execution import ApprovedJob
    runner = BundledDemoRunner()
    def timeout(*args, **kwargs):
        assert "NEBIUS_API_KEY" not in kwargs["env"]
        assert args[0][1] == "-I"
        raise subprocess.TimeoutExpired(args[0], 15)
    monkeypatch.setattr(subprocess, "run", timeout)
    receipt = runner.submit(ApprovedJob(review_id="test", revision=1,
        plan=plan_demo(json.loads(DEMO_SPEC.read_text()), DEMO_RULE)))
    report = runner.get(receipt.job_id)
    assert report.status == "runner_error"
    assert report.results == []
