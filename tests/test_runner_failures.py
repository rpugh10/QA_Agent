import json
import subprocess

import pytest


def test_timeout_is_not_an_api_defect_and_credentials_are_not_inherited(monkeypatch):
    from app.execution import ApprovedJob
    from app.http_runner import HttpRunner
    from app.plan_models import TestPlan
    import app.http_runner as module
    monkeypatch.setenv('QA_TARGETS',json.dumps({'test':'https://example.test'}))
    monkeypatch.setenv('NEBIUS_API_KEY','must-not-be-inherited')
    monkeypatch.setattr(module,'pin_target',lambda url:{'origin':url,'address':'93.184.216.34'})
    def timeout(*args,**kwargs):
        assert 'NEBIUS_API_KEY' not in kwargs['env']
        assert args[0][1] == '-I'
        assert kwargs['timeout'] == 60
        raise subprocess.TimeoutExpired(args[0],60)
    monkeypatch.setattr(subprocess,'run',timeout)
    plan=TestPlan(cases=[{'name':'Test','requirement_references':['Rule'],
        'request':{'method':'GET','path':'/health'},'setup_requirements':[],
        'expected_behavior':[{'description':'200','requirement_reference':'Rule','status_code':200}],
        'clarification_questions':[]}],clarification_questions=[])
    runner=HttpRunner()
    receipt=runner.submit(ApprovedJob(review_id='review',revision=1,target_id='test',plan=plan))
    report=runner.get(receipt.job_id)
    assert report.status == 'runner_error'
    assert report.results == []
    assert report.summary == {}
    assert 'manual reset' in report.error


def test_worker_rejects_header_injection_and_unresolved_templates():
    from app.http_worker import run_step
    target={'origin':'https://example.test','address':'93.184.216.34'}
    expected=[{'description':'200','requirement_reference':'Rule','status_code':200}]
    for request in ({'method':'GET','path':'//evil.example'},
                    {'method':'GET','path':'/items/{id}'},
                    {'method':'GET','path':'/health','headers':{'Host':'evil.example'}},
                    {'method':'GET','path':'/health','headers':{'Accept':'text/plain\r\nInjected: x'}}):
        assert run_step({'request':request,'expected_behavior':expected},target)['outcome']=='unsupported'


def test_invalid_json_cannot_pass_null_or_absence_assertion():
    from app.http_worker import check_expectations
    checks = check_expectations([{'requirement_reference':'Rule','status_code':None,
        'json_assertions':[{'pointer':'','operator':'equals','value':None},
                           {'pointer':'/missing','operator':'not_exists'}]}],200,None,json_valid=False)
    assert all(not check['passed'] for check in checks)
