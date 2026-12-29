import hashlib
import io
import json
import stat
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from appliance import host_agent as h
from test_appliance_ops import submit, wait_job

UUID = "12345678-1234-1234-1234-123456789abc"
STORAGE = json.dumps({"mount":"/mnt/lancache","uuid":UUID}).encode()
COMPOSE = (Path(__file__).resolve().parents[2]/"appliance/compose.yaml").read_bytes()
LEGACY_COMPOSE = COMPOSE.replace(b"name: lancache\n", b"", 1).replace(
    b'    ports:\n      - "80:80/tcp"\n      - "443:443/tcp"\n', b"    network_mode: host\n")
GUARD = b"""# XCache managed SNI self-loop guard dependency
[Unit]
Requires=xcache-sni-guard.service
After=xcache-sni-guard.service
[Service]
# Re-discover the verified network immediately before force-recreate; then
# tighten an exclusive bridge fallback to the actual live cache endpoint.
ExecStartPre=/usr/local/sbin/xcache-sni-guard prepare
ExecStartPost=/usr/local/sbin/xcache-sni-guard apply
"""


class Host:
    def __init__(self):
        self.data = {h.COMPOSE:COMPOSE, h.STORAGE:STORAGE, h.BACKUP_PATHS[0]:b"script"}
        self.uuid = UUID
        self.fail = False
        self.guard_active = True
        self.guard_dropin = GUARD
        self.writes = []
        self.calls = []

    def read(self, path):
        if str(path) == h.GUARD_DROPIN:
            if self.guard_dropin is None: raise FileNotFoundError()
            return self.guard_dropin
        if str(path) not in self.data:
            raise FileNotFoundError()
        return self.data[str(path)]

    def write(self, path, data):
        self.writes.append((str(path), data))
        if data is None:
            self.data.pop(str(path),None)
        else:
            self.data[str(path)] = data

    def run(self, argv, timeout=90):
        self.calls.append(argv)
        if argv == ("/usr/bin/systemctl","is-active","xcache-sni-guard.service"):
            return SimpleNamespace(returncode=0 if self.guard_active else 3,
                                   stdout="active" if self.guard_active else "inactive")
        if argv[0].endswith("findmnt"):
            return SimpleNamespace(returncode=0,stdout="xfs "+self.uuid)
        if argv[0].endswith("docker") and "config" in argv:
            return SimpleNamespace(returncode=int(self.fail),stdout="")
        raise AssertionError(argv)


@pytest.fixture
def setup(tmp_path):
    host=Host()
    now=[100.]
    a=h.Agent(tmp_path,runner=host.run,reader=host.read,writer=host.write,
              boot=lambda:"boot",now=lambda:now[0],delay=lambda _:None,
              backup_paths=tuple(host.data))
    job=submit(a,"backup","configuration")
    wait_job(a,"succeeded")
    raw=(a.backups/(job["id"]+".zip")).read_bytes()
    return a,host,now,job,raw


def preview(a,raw,actor="admin"):
    return a.restore_preview(actor,h.digest(raw),len(raw))


def test_reviewed_template_hash():
    assert hashlib.sha256(COMPOSE).hexdigest()==h.COMPOSE_SHA
    assert hashlib.sha256(LEGACY_COMPOSE).hexdigest()==h.LEGACY_HOST_COMPOSE_SHA
    assert hashlib.sha256(GUARD).hexdigest()==h.GUARD_DROPIN_SHA


def test_signed_branded_archive_and_noop(setup):
    a,host,_,job,raw=setup
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        assert set(z.namelist())=={"xcache/cache/compose.yaml","xcache/cache/storage.json","xcache/bin/autotune","manifest.json"}
        manifest=json.loads(z.read("manifest.json"))
        assert manifest["schema"]==2
        assert h.manifest_signature(manifest,a.signing_key())==manifest["signature"]
    assert stat.S_IMODE((a.state/"backup.key").stat().st_mode)==0o600
    assert preview(a,raw)["nonce"] is None
    assert not host.writes


def test_restore_bound_actor_replay_and_rollback_record(setup):
    a,host,_,job,raw=setup
    host.data[h.COMPOSE]=b"damaged"
    host.data[h.BACKUP_PATHS[0]]=b"do not replace"
    p=preview(a,raw)
    assert p["has_changes"] and p["mount_compatible"] and p["signed"]
    assert p["skipped"]==["xcache/bin/autotune"]
    assert p["files"][0]["change"]=="replace"
    for actor,confirmation in [("viewer","RESTORE"),("admin","yes")]:
        with pytest.raises(h.Rejected):
            a.restore_submit(actor,p["nonce"],confirmation)
    j=a.restore_submit("admin",p["nonce"],"RESTORE")
    result=wait_job(a,"succeeded")
    assert result["rollback_id"]==j["id"]
    assert host.data[h.COMPOSE]==COMPOSE
    assert host.data[h.BACKUP_PATHS[0]]==b"do not replace"
    assert host.writes==[(h.COMPOSE,COMPOSE)]
    record=a.rollbacks/(j["id"]+".json")
    assert stat.S_IMODE(record.stat().st_mode)==0o600
    assert all("restart" not in x for x in host.calls)
    with pytest.raises(h.Rejected):
        a.restore_submit("admin",p["nonce"],"RESTORE")


def test_signed_legacy_host_template_preview_only(setup):
    a,host,_,_,_=setup
    host.data[h.COMPOSE]=LEGACY_COMPOSE
    job=submit(a,"backup","configuration")
    wait_job(a,"succeeded")
    raw=(a.backups/(job["id"]+".zip")).read_bytes()
    host.data[h.COMPOSE]=COMPOSE
    p=preview(a,raw)
    assert p["signed"] and p["has_changes"]
    assert p["nonce"] is None and "preview-only" in p["blocked_reason"]
    assert not host.writes


def test_bridge_restore_requires_active_reviewed_guard_and_rechecks(setup):
    a,host,_,_,raw=setup
    host.data[h.COMPOSE]=b"changed"
    for guard, active in ((None,True),(b"unreviewed",True),(GUARD,False)):
        host.guard_dropin=guard;host.guard_active=active
        p=preview(a,raw)
        assert p["nonce"] is None and p["blocked_reason"]
    host.guard_dropin=GUARD;host.guard_active=True
    p=preview(a,raw)
    assert p["nonce"] and not p["blocked_reason"]
    host.guard_active=False
    with pytest.raises(h.Rejected):
        a.restore_submit("admin",p["nonce"],"RESTORE")
    assert not host.writes


def test_failed_validation_reverts_changes(setup):
    a,host,_,_,raw=setup
    host.data[h.COMPOSE]=b"damaged"
    host.data.pop(h.STORAGE)
    p=preview(a,raw)
    host.fail=True
    a.restore_submit("admin",p["nonce"],"RESTORE")
    result=wait_job(a,"failed")
    assert result["rollback_state"]=="restored"
    assert host.data[h.COMPOSE]==b"damaged"
    assert h.STORAGE not in host.data


def test_expired_changed_and_wrong_mount(setup):
    a,host,now,_,raw=setup
    host.data[h.COMPOSE]=b"changed"
    p=preview(a,raw)
    now[0]+=121
    with pytest.raises(h.Rejected):
        a.restore_submit("admin",p["nonce"],"RESTORE")
    p=preview(a,raw)
    host.data[h.COMPOSE]=b"another change"
    with pytest.raises(h.Rejected):
        a.restore_submit("admin",p["nonce"],"RESTORE")
    host.uuid="87654321-1234-1234-1234-123456789abc"
    with pytest.raises(h.Rejected):
        preview(a,raw)
    assert not host.writes


def test_only_exact_retained_digest_and_actor(setup):
    a,host,_,_,raw=setup
    for data,actor in [(raw+b"X","admin"),(raw,"viewer")]:
        with pytest.raises(h.Rejected):
            preview(a,data,actor)
    assert not host.writes


def modify_archive(raw, modify):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        members=[(i,z.read(i)) for i in z.infolist()]
    output=io.BytesIO()
    with zipfile.ZipFile(output,"w",compression=zipfile.ZIP_DEFLATED) as z:
        for i,data in modify(members):
            z.writestr(i,data)
    return output.getvalue()


@pytest.mark.parametrize("kind",["traversal","symlink","duplicate","oversize","hash","signature","unexpected"])
def test_malformed_retained_archives_rejected(setup,kind):
    a,host,_,job,raw=setup
    def modify(members):
        i,data=members[0]
        if kind=="traversal": i.filename="../../etc/shadow"
        elif kind=="symlink": i.external_attr=(stat.S_IFLNK|0o777)<<16
        elif kind=="duplicate": members.append((i,data))
        elif kind=="oversize": members[0]=(i,b"x"*(h.BACKUP_LIMIT+1))
        elif kind=="hash": members[0]=(i,b"tampered")
        elif kind=="unexpected": i.filename="xcache/credentials"
        elif kind=="signature":
            info,manifest=members[-1]
            m=json.loads(manifest);m["signature"]="0"*64
            members[-1]=(info,json.dumps(m).encode())
        return members
    tampered=modify_archive(raw,modify)
    path=a.backups/(job["id"]+".zip")
    path.write_bytes(tampered)
    with pytest.raises(h.Rejected):
        preview(a,tampered)
    assert not host.writes


def test_legacy_same_host_exact_retained_archive(setup):
    a,host,_,job,_=setup
    files={p.lstrip("/"):host.data[p] for p in a.backup_paths}
    manifest={"schema":1,"id":job["id"],"created_at":100,
              "files":{p:h.digest(v) for p,v in files.items()},"missing":[],
              "scope":"configuration only; not a data or secrets backup"}
    output=io.BytesIO()
    with zipfile.ZipFile(output,"w") as z:
        for p,data in files.items(): z.writestr(p,data)
        z.writestr("manifest.json",json.dumps(manifest))
    raw=output.getvalue()
    (a.backups/(job["id"]+".zip")).write_bytes(raw)
    host.data[h.COMPOSE]=b"damaged"
    plan=preview(a,raw)
    assert plan["signed"] is False
    a.restore_submit("admin",plan["nonce"],"RESTORE")
    wait_job(a,"succeeded")
    assert host.data[h.COMPOSE]==COMPOSE


def test_restore_rollback_failure_is_not_reported_as_success(setup):
    a,host,_,_,raw=setup
    host.data[h.COMPOSE]=b"old"
    original_writer=host.write
    def fail_rollback(path,data):
        if data==b"old":
            raise OSError("simulated failure")
        original_writer(path,data)
    a.writer=fail_rollback
    host.fail=True
    p=preview(a,raw)
    a.restore_submit("admin",p["nonce"],"RESTORE")
    result=wait_job(a,"failed")
    assert result["rollback_state"]=="manual_recovery_required"
    assert (a.rollbacks/(result["rollback_id"]+".json")).is_file()


def test_restore_routes_require_auth_and_reject_upload(monkeypatch,setup):
    import asyncio
    from fastapi import FastAPI,HTTPException
    from backend import appliance
    from test_appliance_ops import call
    a,host,_,_,raw=setup
    host.data[h.COMPOSE]=b"damaged"
    monkeypatch.setenv("XCACHE_OPS_RELAY","a"*64)
    monkeypatch.setenv("XCACHE_OPS_OPERATOR","admin")
    monkeypatch.setenv("XCACHE_OPS_ORIGIN","https://xcache.example")
    monkeypatch.delenv("XCACHE_OPS_ORIGINS",raising=False)
    headers={"X-XCache-Relay":"a"*64,"X-XCache-Operator":"admin","Origin":"https://xcache.example","Host":"xcache.example",
             "X-XCache-Operation":"1","Content-Type":"application/json","Sec-Fetch-Site":"same-origin"}
    def dispatch(data):
        try:return a.dispatch(data)
        except h.Rejected as e:raise HTTPException(e.status,str(e))
    monkeypatch.setattr(appliance,"relay",dispatch)
    app=FastAPI();app.include_router(appliance.router)
    args={"sha256":h.digest(raw),"size":len(raw)}
    sc,_=asyncio.run(call(app,"POST","/api/appliance/restore/preview",{**headers,"Origin":"https://evil.example"},args))
    assert sc==403
    sc,_=asyncio.run(call(app,"POST","/api/appliance/restore/preview",headers,{**args,"archive":"arbitrary bytes"}))
    assert sc==422
    sc,data=asyncio.run(call(app,"POST","/api/appliance/restore/preview",headers,args))
    assert sc==200
    plan=json.loads(data)
    sc,_=asyncio.run(call(app,"POST","/api/appliance/restore/execute",headers,{"nonce":plan["nonce"],"confirmation":"yes"}))
    assert sc==422
    sc,_=asyncio.run(call(app,"POST","/api/appliance/restore/execute",headers,{"nonce":plan["nonce"],"confirmation":"RESTORE"}))
    assert sc==202
    wait_job(a,"succeeded")
