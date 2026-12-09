import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import Mock

import pytest


@pytest.fixture
def target_server():
    state = {"value": None, "calls": 0}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def reply(self, status, body=None):
            state["calls"] += 1
            self.send_response(status)
            if self.path == "/redirect":
                self.send_header("Location", "http://169.254.169.254/")
            self.end_headers()
            if body is not None:
                self.wfile.write(json.dumps(body).encode())
        def do_GET(self):
            if self.path == "/authed":
                self.reply(200 if self.headers.get('Authorization') == 'Bearer fixture-secret' else 401)
            elif self.path == "/redirect":
                self.reply(302)
            else:
                self.reply(200, {"value": state["value"]})
        def do_POST(self):
            state["value"] = 1
            self.reply(201)
        def do_PATCH(self):
            state["value"] = 2
            self.reply(200, {"value": 2})
        def do_DELETE(self):
            state["value"] = None
            self.reply(204)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", state
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)


def behavior(status, assertions=None):
    return [{"description": "Explicit test contract", "requirement_reference": "Test requirement",
             "status_code": status, "json_assertions": assertions or []}]


def case(path="/item", expected=200):
    return {"name": "Check item", "requirement_references": ["Test requirement"],
            "request": {"method": "GET", "path": path}, "setup_requirements": [],
            "expected_behavior": behavior(expected), "clarification_questions": []}


def create(client, monkeypatch, cases):
    from app import main
    from app.plan_models import TestPlan
    monkeypatch.setattr(main, "analyze_specification", Mock(return_value=TestPlan(cases=cases, clarification_questions=[])))
    response = client.post("/upload", files={"file": ("spec.json", json.dumps({
        "openapi": "3.0.3", "info": {"title": "Test", "version": "1"}, "paths": {},
    }).encode())}, data={"rule": "Test requirement"})
    assert response.status_code == 200
    return response.json()["review_id"]


def configure(monkeypatch, origin):
    from app import main
    from app.http_runner import HttpRunner
    monkeypatch.setenv("QA_TARGETS", json.dumps({"test": origin}))
    monkeypatch.setenv("QA_ALLOW_PRIVATE_TARGETS", "1")
    main.app.state.runner = HttpRunner()


def approve_target(client, review_id):
    url = f"/reviews/{review_id}"
    selected = client.post(url + "/target", json={"revision": 1, "target_id": "test"})
    assert selected.status_code == 200
    assert selected.json()["revision"] == 2
    assert client.post(url + "/approve", json={"revision": 2, "approve": True}).status_code == 200
    return url


def test_real_http_worker_state_changes_cleanup_and_evidence(client, monkeypatch, target_server):
    origin, state = target_server
    configure(monkeypatch, origin)
    row = case()
    row["request"] = {"method": "PATCH", "path": "/item", "body": {"value": 2}}
    row["expected_behavior"] = behavior(200, [{"pointer": "/value", "operator": "equals", "value": 2}])
    row["setup_steps"] = [{"request": {"method": "POST", "path": "/item"}, "expected_behavior": behavior(201)}]
    row["verification_steps"] = [{"request": {"method": "GET", "path": "/item"}, "expected_behavior": row["expected_behavior"]}]
    row["cleanup_steps"] = [{"request": {"method": "DELETE", "path": "/item"}, "expected_behavior": behavior(204)}]
    review_id = create(client, monkeypatch, [row, case(expected=201), case('/redirect')])
    url = approve_target(client, review_id)
    receipt = client.post(url + "/execute", json={"revision": 2})
    assert receipt.status_code == 202
    report = client.get('/executions/' + receipt.json()["job_id"]).json()
    assert report["status"] == "completed", report
    assert report["summary"] == {"passed": 1, "api_defect": 1, "blocked": 1}
    assert state["value"] is None
    assert state["calls"] == 6
    assert len(report["results"][0]["steps"]) == 4
    calls = state["calls"]
    assert client.post(url + '/execute', json={"revision": 2}).json() == receipt.json()
    assert state["calls"] == calls  # Idempotent for the approved revision and target.
    artifact = client.get('/executions/' + receipt.json()["job_id"] + '/artifact')
    assert artifact.status_code == 200
    assert artifact.json()["cases"][0]["request"]["method"] == "PATCH"
    assert 'response_body' not in json.dumps(report)


def test_target_change_invalidates_approval(client, monkeypatch, target_server):
    configure(monkeypatch, target_server[0])
    review_id = create(client, monkeypatch, [case()])
    url = approve_target(client, review_id)
    response = client.post(url + '/target', json={"revision": 2, "target_id": "test"})
    assert response.json()["approved_revision"] is None
    assert client.post(url + '/execute', json={"revision": 3}).status_code == 409


@pytest.mark.parametrize('url', ['file:///etc/passwd','http://user:secret@example.com','http://example.com/path','http://example.com?x=1'])
def test_invalid_administrator_targets(monkeypatch, url):
    from app.targets import configured_targets
    monkeypatch.setenv('QA_TARGETS', json.dumps({'target': url}))
    with pytest.raises(ValueError):
        configured_targets()


def test_private_and_metadata_policies(monkeypatch):
    from app.targets import pin_target
    monkeypatch.delenv('QA_ALLOW_PRIVATE_TARGETS', raising=False)
    with pytest.raises(ValueError):
        pin_target('http://127.0.0.1:9000')
    monkeypatch.setenv('QA_ALLOW_PRIVATE_TARGETS','1')
    with pytest.raises(ValueError):
        pin_target('http://169.254.169.254')
    assert pin_target('http://127.0.0.1:9000')['address'] == '127.0.0.1'


def test_authentication_and_public_health(client, monkeypatch):
    monkeypatch.setenv('QA_ACCESS_TOKEN','test-application-token')
    assert client.get('/health').status_code == 200
    assert client.get('/targets').status_code == 401
    assert client.get('/targets',headers={'Authorization':'Bearer test-application-token'}).status_code == 200


def test_json_assertions_preserve_types_and_pointers():
    from app.http_worker import pointer_value, json_equal
    assert pointer_value({'a/b': {'~': 3}}, '/a~1b/~0') == (True,3)
    assert pointer_value({'x': []},'/x/1') == (False,None)
    assert not json_equal({'x': [True]}, {'x': [1]})


def test_target_credentials_are_injected_without_evidence_exposure(client, monkeypatch, target_server):
    configure(monkeypatch, target_server[0])
    monkeypatch.setenv('QA_TARGET_AUTH', json.dumps({'test':{'Authorization':'Bearer fixture-secret'}}))
    review_id = create(client, monkeypatch, [case('/authed')])
    url = approve_target(client, review_id)
    receipt = client.post(url + '/execute', json={'revision':2}).json()
    report = client.get('/executions/' + receipt['job_id']).json()
    assert report['summary'] == {'passed':1}
    assert 'fixture-secret' not in json.dumps(report)
    artifact = client.get('/executions/' + receipt['job_id'] + '/artifact').text
    assert 'fixture-secret' not in artifact
