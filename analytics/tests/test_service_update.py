import base64
import hashlib
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace
import pytest
from appliance import host_agent as h
from backend import appliance, service_release

SOURCE=Path(__file__).resolve().parents[1]/"appliance/service-update.py"
loader=importlib.machinery.SourceFileLoader("service_update_fixture",str(SOURCE))
spec=importlib.util.spec_from_loader(loader.name,loader)
w=importlib.util.module_from_spec(spec);loader.exec_module(w)

def transition(now=100):
    scope=w.SCOPES["cache"];repo=scope["repo"]
    return {"schema":1,"issued_at":now-1,"expires_at":now+60,"services":{"cache":{
        "version":"1.0.1","sequence":1,"previous":repo+"@sha256:"+"a"*64,"candidate":repo+"@sha256:"+"b"*64,
        "previous_id":"sha256:"+"c"*64,"candidate_id":"sha256:"+"d"*64,"compatibility":scope["contract"],"evidence_sha256":"e"*64}}}

def test_reject_mutable_foreign_expired_and_database_release():
    value=transition()
    assert w.validate_manifest(w.canonical(value),100)==value
    for field,replacement in [("candidate","lancachenet/monolithic:latest"),("candidate","evil.example/foo@sha256:"+"a"*64),("compatibility","unchecked"),("sequence",True)]:
        invalid=transition();invalid["services"]["cache"][field]=replacement
        with pytest.raises(w.Refused):w.validate_manifest(w.canonical(invalid),100)
    with pytest.raises(w.Refused):w.validate_manifest(w.canonical(value),161)
    value["services"]["clickhouse"]=value["services"].pop("cache")
    with pytest.raises(w.Refused):w.validate_manifest(w.canonical(value),100)

def test_real_signature_verification_and_tamper(tmp_path,monkeypatch):
    # The fixture directory alone is allowed for this test (production rejects
    # writable ancestors). Real Ed25519 verification, not a mock signature.
    monkeypatch.setattr(w,"trusted_dirs",lambda _:None)
    key=tmp_path/"private";pub=tmp_path/"public";catalog=tmp_path/"catalog"
    raw=tmp_path/"manifest";sig=tmp_path/"signature"
    subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(key)],check=True)
    subprocess.run(["openssl","pkey","-in",str(key),"-pubout","-out",str(pub)],check=True)
    now=int(time.time())
    raw.write_bytes(w.canonical(transition(now)))
    subprocess.run(["openssl","pkeyutl","-sign","-inkey",str(key),"-rawin","-in",str(raw),"-out",str(sig)],check=True)
    catalog.write_bytes(w.canonical({"manifest":base64.b64encode(raw.read_bytes()).decode(),"signature":base64.b64encode(sig.read_bytes()).decode()}));catalog.chmod(0o600)
    monkeypatch.setattr(w.os,"geteuid",lambda:0)
    # CI runs user-owned temp files; emulate ownership check only, leaving
    # subprocess signature validation itself real.
    original=w.read
    monkeypatch.setattr(w,"read",lambda path,*a,**kw:Path(path).read_bytes())
    worker=w.Worker(state=tmp_path,policy=tmp_path/"policy",key=pub,catalog=catalog)
    assert worker.signed_catalog()[0]["services"]["cache"]["version"]=="1.0.1"
    bad=transition(now);bad["services"]["cache"]["sequence"]=2
    catalog.write_bytes(w.canonical({"manifest":base64.b64encode(w.canonical(bad)).decode(),"signature":base64.b64encode(sig.read_bytes()).decode()}))
    with pytest.raises(w.Refused):worker.signed_catalog()

def test_scope_and_guard_normalization():
    assert set(w.SCOPES)=={"cache","collector"}
    data={"nftables":[{"metainfo":{"v":1}},{"chain":{"name":"output","hook":"output","prio":-5}},{"chain":{"name":"prerouting","hook":"prerouting","prio":-110}},
          {"rule":{"chain":"output","expr":[{"counter":{"packets":1,"bytes":42}}]}},{"rule":{"chain":"prerouting","expr":[{"counter":{"packets":2,"bytes":44}}]}}]}
    before=w.normalize_guard(data)
    data["nftables"][3]["rule"]["expr"][0]["counter"]["packets"]=100
    assert w.normalize_guard(data)==before
    data["nftables"][3]["rule"]["expr"].append({"accept":None})
    assert w.normalize_guard(data)!=before
    data["nftables"].pop(2)
    with pytest.raises(w.Refused):w.normalize_guard(data)

def test_fixed_service_worker_argv_and_no_database_target():
    args=h.service_worker_command("cache","a"*64,"b"*32)
    assert args[-4:]==("--apply","cache","a"*64,"b"*32)
    assert "--property=ProtectSystem=strict" in args
    cap=next(v for v in args if v.startswith("--property=CapabilityBoundingSet="))
    assert "CAP_NET_ADMIN" in cap and all(k not in cap for k in ("CAP_SYS_ADMIN","CAP_SYS_BOOT","CAP_NET_RAW"))
    assert all("image@" not in arg for arg in args)
    with pytest.raises(ValueError):h.service_worker_command("clickhouse","a"*64,"b"*32)
    with pytest.raises(ValueError):h.service_worker_command("cache","../../bad","b"*32)

def test_nonce_bound_to_actor_kind_and_exact_signed_plan(tmp_path,monkeypatch):
    class Agent(h.Agent):
        service_update_supported=True
        def power_profile_ready(self):return True
    def status(*_):
        rows={k:{"supported":True,"plan_sha":"a"*64,"version":"v2","job":None,"reason":"fixture"} for k in h.SERVICE_KINDS}
        return {"services":rows,"busy":False,"recovery_required":False}
    monkeypatch.setattr(h,"service_worker_status",status)
    a=Agent(tmp_path,boot=lambda:"fixture")
    p=a.service_update_challenge("admin","cache")
    with pytest.raises(h.Rejected):a.service_update_submit("other","cache",p["nonce"],"UPDATE",True)
    with pytest.raises(h.Rejected):a.service_update_submit("admin","collector",p["nonce"],"UPDATE",True)
    with pytest.raises(h.Rejected):a.service_update_submit("admin","cache",p["nonce"],"UPDATE",False)
    class Thread:
        def __init__(self,*args,**kwargs):pass
        def start(self):pass
    monkeypatch.setattr(h.threading,"Thread",Thread)
    job=a.service_update_submit("admin","cache",p["nonce"],"UPDATE",True)
    assert job["state"]=="queued" and job["target"]=="cache"
    assert h.service_recovery_pending(tmp_path)
    with pytest.raises(h.Rejected):a.service_update_submit("admin","cache",p["nonce"],"UPDATE",True)

def test_backend_relay_scope_not_browser_image(monkeypatch):
    calls=[]
    monkeypatch.setattr(appliance,"actor",lambda request,**kw:"admin")
    monkeypatch.setattr(appliance,"relay",lambda payload:(calls.append(payload) or {"services":{}}))
    monkeypatch.setattr(appliance.service_catalog_cache,"check",lambda:{"state":"available","manifest":"fixture","signature":"fixture"})
    result=appliance.service_update_check(None,appliance.ServiceReview(kind="cache"))
    assert result["catalog_state"]=="reviewed"
    assert calls[-1]=={"op":"service_catalog","actor":"admin","kind":"cache","manifest":"fixture","signature":"fixture"}
    with pytest.raises(Exception):appliance.ServiceReview(kind="cache",image="lancachenet/monolithic:latest")
    with pytest.raises(Exception):appliance.ServiceReview(kind="clickhouse")


def test_product_peer_exact_canonical_format_only():
    repo=w.PRODUCT_REPOS
    raw=("services:\n  backend:\n    image: "+repo["backend"]+"@sha256:"+"a"*64+"\n  frontend:\n    image: "+repo["frontend"]+"@sha256:"+"b"*64+"\n").encode()
    assert w.validate_product_peer(raw)
    for wrong in (raw+b"  collector:\n    image: forbidden:latest\n",raw.replace(b"sha256:",b"tag:"),raw.replace(b"ghcr.io",b"untrusted.example")):
        with pytest.raises(w.Refused):w.validate_product_peer(wrong)
