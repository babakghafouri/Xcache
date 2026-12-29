"""Publication gate unit tests only; never publish or contact a deployment."""
import importlib.util
import json
from pathlib import Path
import pytest

MODULE=Path(__file__).resolve().parents[1]/"appliance"/"service_catalog_release.py"
spec=importlib.util.spec_from_file_location("service_catalog_release",MODULE)
r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)

def proof(kind="cache"):
    return {"schema":1,"rehearsal":"real-published-digest-pair","kind":kind,
            "commit":"a"*40,"run_id":42,"run_attempt":2,"version":"2.1",
            "sequence":4,"previous":r.REPOS[kind]+"@sha256:"+"b"*64,
            "candidate":r.REPOS[kind]+"@sha256:"+"c"*64,
            "previous_id":"sha256:"+"d"*64,"candidate_id":"sha256:"+"e"*64,
            "compatibility":r.COMPATIBILITY[kind],"checks":sorted(r.CHECKS[kind])}

@pytest.mark.parametrize("kind",["cache","collector"])
def test_accept_actual_exact_pair(kind):
    raw=r.canonical(proof(kind)); out=r.validate_proof(raw,kind,"a"*40,42,2)
    assert out["evidence_sha256"]==r.sha(raw)
    assert out["sequence"]==4 and out["previous"]!=out["candidate"]

@pytest.mark.parametrize("field,value",[
    ("rehearsal","synthetic"),("checks",[]),("commit","b"*40),("run_id",43),
    ("run_attempt",1),("candidate_id","sha256:"+"d"*64),("sequence",True),
    ("candidate","lancachenet/monolithic:latest"),("candidate","host/evil@sha256:"+"f"*64),
])
def test_fail_closed(field,value):
    p=proof();p[field]=value
    with pytest.raises(r.Refused):
        r.validate_proof(r.canonical(p),"cache","a"*40,42,2)

def test_duplicate_json_refused():
    with pytest.raises(r.Refused):r.decode(b'{"kind":"cache","kind":"collector"}')

def test_incomplete_publisher_metadata_refused(monkeypatch):
    def fake(path):
        return {"id":42,"workflow_id":1,"path":r.PAIR_PATH,"status":"completed","conclusion":"success",
                "event":"push","head_branch":"main","head_sha":"a"*40,"repository":{"full_name":r.REPO},
                "head_repository":{"full_name":r.REPO},"run_attempt":2}
    monkeypatch.setattr(r,"api",fake);monkeypatch.setattr(r,"workflow_identity",lambda path:1)
    with pytest.raises(r.Refused):r.workflow_run(42,r.PAIR_PATH,"a"*40)

@pytest.mark.parametrize("env",[
    {"name":"xcache-release","protection_rules":[]},
    {"name":"xcache-release","protection_rules":[{"type":"required_reviewers","reviewers":[{"id":1}],"prevent_self_review":False}]},
    {"name":"xcache-release","protection_rules":[{"type":"required_reviewers","reviewers":[],"prevent_self_review":True}]},
])
def test_unprotected_environment_refused(monkeypatch,env):
    monkeypatch.setattr(r,"api",lambda path:env)
    with pytest.raises(r.Refused):r.verify_environment()

def test_protected_environment_requires_independent_reviewers(monkeypatch):
    monkeypatch.setattr(r,"api",lambda path:{"name":"xcache-release","protection_rules":[
        {"type":"required_reviewers","reviewers":[{"id":1}],"prevent_self_review":True}]})
    r.verify_environment()
