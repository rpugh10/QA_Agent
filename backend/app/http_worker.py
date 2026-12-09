"""Trusted interpreter for declarative tests. No eval, imports or code from a plan."""
import http.client
import ipaddress
import json
import socket
import sys
import time
from urllib.parse import quote, urlencode, urlsplit

MAX_BODY = 65536


def pointer_value(body, pointer):
    value = body
    if pointer == "":
        return True, value
    try:
        for segment in pointer[1:].split("/"):
            segment = segment.replace("~1", "/").replace("~0", "~")
            if isinstance(value, list):
                if not segment.isdigit():
                    return False, None
                value = value[int(segment)]
            else:
                value = value[segment]
        return True, value
    except (KeyError, IndexError, TypeError):
        return False, None


def json_equal(first, second):
    # bool is a subclass of int in Python; JSON boolean and number are distinct.
    if isinstance(first, bool) != isinstance(second, bool):
        return False
    if isinstance(first, dict) and isinstance(second, dict):
        return first.keys() == second.keys() and all(json_equal(first[k], second[k]) for k in first)
    if isinstance(first, list) and isinstance(second, list):
        return len(first) == len(second) and all(json_equal(a, b) for a, b in zip(first, second))
    return first == second


def check_expectations(expectations, status, body, json_valid=True):
    checks = []
    for expected in expectations:
        reference = expected["requirement_reference"]
        if expected.get("status_code") is not None:
            checks.append({"kind": "status", "source": reference, "expected": expected["status_code"],
                           "actual": status, "passed": status == expected["status_code"]})
        for assertion in expected.get("json_assertions", []):
            exists, actual = pointer_value(body, assertion["pointer"])
            operator = assertion.get("operator", "equals")
            passed = json_valid and (exists if operator == "exists" else not exists if operator == "not_exists" else exists and json_equal(actual, assertion.get("value")))
            # Evidence retains the result, not arbitrary response values that may contain secrets.
            checks.append({"kind": "json", "source": reference, "pointer": assertion["pointer"],
                           "operator": operator, "passed": passed})
    return checks


def run_step(step, target):
    request = step["request"]
    method, path = request["method"], request["path"]
    for name, value in request.get("path_parameters", {}).items():
        path = path.replace("{" + name + "}", quote(str(value), safe=""))
    if (not path.startswith("/") or path.startswith("//") or any(ch in path for ch in "\r\n?#\\")
            or "{" in path or "}" in path or method not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}):
        return {"outcome": "unsupported", "reason": "Invalid or unresolved request path/method."}
    expectations = step["expected_behavior"]
    if not expectations or any(e.get("status_code") is None and not e.get("json_assertions") for e in expectations):
        return {"outcome": "unsupported", "reason": "Each expectation needs an executable status or JSON assertion."}
    headers = request.get("headers", {})
    if any(key.lower() not in {"accept", "content-type"} or "\r" in value or "\n" in value for key, value in headers.items()):
        return {"outcome": "unsupported", "reason": "Only Accept and Content-Type request headers are supported."}
    query = request.get("query_parameters", {})
    if query:
        path += "?" + urlencode(query, doseq=True)
    origin = urlsplit(target["origin"])
    port = origin.port or (443 if origin.scheme == "https" else 80)
    connection_cls = http.client.HTTPSConnection if origin.scheme == "https" else http.client.HTTPConnection
    connection = connection_cls(origin.hostname, port=port, timeout=5)
    # Pin TCP to the validated numeric address. TLS still checks the configured hostname.
    ipaddress.ip_address(target["address"])
    connection._create_connection = lambda address, timeout, source=None: socket.create_connection((target["address"], port), timeout, source)
    payload = None if request.get("body") is None else json.dumps(request["body"]).encode()
    # Only the administrator-configured target can inject credentials, never the model.
    headers = {**headers, **target.get("headers", {})}
    if payload is not None:
        headers.setdefault("Content-Type", "application/json")
    started = time.monotonic()
    try:
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            return {"outcome": "execution_error", "reason": "Response exceeds 64 KiB evidence/parse limit."}
        if 300 <= response.status <= 399:
            return {"outcome": "blocked", "actual_status": response.status, "reason": "Redirects are never followed."}
        try:
            body = json.loads(raw)
            json_valid = True
        except (ValueError, UnicodeError):
            body = None
            json_valid = False
        checks = check_expectations(expectations, response.status, body, json_valid)
        return {"outcome": "passed" if all(check["passed"] for check in checks) else "api_defect",
                "actual_status": response.status, "checks": checks, "response_bytes": len(raw),
                "duration_ms": round((time.monotonic() - started) * 1000),
                "request": {"method": method, "path": request["path"], "query_keys": list(query)},
                "coverage": "Declared status and JSON-pointer assertions only; prose is not evaluated."}
    except (OSError, http.client.HTTPException, ValueError):
        return {"outcome": "connection_error", "reason": "Request failed or timed out; no API defect inferred."}
    finally:
        connection.close()


def execute(plan, target):
    results = []
    for case in plan["cases"]:
        result = {"name": case["name"], "requirement_references": case["requirement_references"], "steps": []}
        setup = case.get("setup_steps", [])
        if case.get("setup_requirements") and not setup:
            result.update(outcome="setup_required", reason="Prose setup requirements need explicit executable setup steps.")
            results.append(result)
            continue
        try:
            for step in setup:
                evidence = run_step(step, target)
                result["steps"].append({"phase": "setup", **evidence})
                if evidence["outcome"] != "passed":
                    break
            if any(step["outcome"] != "passed" for step in result["steps"]):
                result["outcome"] = "setup_error"
            else:
                evidence = run_step(case, target)
                result["steps"].append({"phase": "test", **evidence})
                result["outcome"] = evidence["outcome"]
                if evidence["outcome"] in {"passed", "api_defect"}:
                    for step in case.get("verification_steps", []):
                        evidence = run_step(step, target)
                        result["steps"].append({"phase": "verification", **evidence})
                        if evidence["outcome"] != "passed":
                            result["outcome"] = evidence["outcome"]
        finally:
            for step in case.get("cleanup_steps", []):
                evidence = run_step(step, target)
                result["steps"].append({"phase": "cleanup", **evidence})
                if evidence["outcome"] != "passed":
                    result["outcome"] = "cleanup_error"
        results.append(result)
    return results


if __name__ == "__main__":
    if sys.platform != "win32":
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (20, 20))
        resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    payload = sys.stdin.buffer.read(262145)
    if len(payload) > 262144:
        raise ValueError("Input too large")
    data = json.loads(payload)
    print(json.dumps(execute(data["plan"], data["target"])))
