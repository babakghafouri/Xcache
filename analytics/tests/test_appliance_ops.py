import asyncio
import base64
import io
import json
import os
import socketserver
import threading
import time
import zipfile
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException, Request
from backend import appliance
from appliance import host_agent as h


class Runner:
    def __init__(self):
        self.calls = []
        self.failure = False

    def __call__(self, argv, timeout=90):
        self.calls.append(argv)
        data = "active\n" if "is-active" in argv else ""
        if "ps" in argv:
            data = "lancache\trunning\nunrelated\trunning\n"
        return SimpleNamespace(returncode=1 if self.failure else 0, stdout=data)


def wait_job(agent, expected, timeout=2):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with agent.lock:
            if agent.jobs and agent.jobs[-1]["state"] == expected:
                return dict(agent.jobs[-1])
        time.sleep(0.01)
    raise AssertionError(agent.jobs)


@pytest.fixture
def runner():
    return Runner()


@pytest.fixture
def agent(tmp_path, runner):
    return h.Agent(tmp_path, runner=runner, boot=lambda: "boot-1", delay=lambda _: None,
                   backup_paths=("/opt/lancache/compose.yaml", "/opt/lancache/storage.json"),
                   reader=lambda p: b"configuration sample" if p.name == "compose.yaml" else
                   b'{"uuid":"local-test","mount":"/mnt/lancache"}')


def submit(agent, action, target, confirmation=""):
    nonce = agent.challenge("admin", action, target)["nonce"]
    return agent.submit("admin", action, target, nonce, confirmation)


def test_fixed_commands_replay_and_confirmation_binding(agent, runner):
    nonce = agent.challenge("admin", "restart", "collector")["nonce"]
    for args in [("admin", "restart", "frontend"), ("another", "restart", "collector")]:
        with pytest.raises(h.Rejected) as e:
            agent.submit(*args, nonce, "")
        assert e.value.status == 409
    job = agent.submit("admin", "restart", "collector", nonce, "")
    assert wait_job(agent, "succeeded")["id"] == job["id"]
    assert runner.calls == [h.RESTART["collector"]]
    with pytest.raises(h.Rejected):
        agent.submit("admin", "restart", "collector", nonce, "")
    with pytest.raises(h.Rejected):
        agent.challenge("admin", "restart", "collector; reboot")
    assert len(runner.calls) == 1


def test_lancache_restart_preserves_analytics_dependency(agent, runner):
    submit(agent, "restart", "lancache")
    wait_job(agent, "succeeded")
    assert runner.calls == [
        ("/usr/bin/systemctl", "restart", "xcache-lancache.service", "xcache-analytics.service")]


def test_expired_confirmation_and_no_concurrent_actions(tmp_path, runner):
    ts = [100.0]
    gate = threading.Event()
    a = h.Agent(tmp_path, runner=runner, boot=lambda: "boot-1", now=lambda: ts[0],
                delay=lambda _: gate.wait(2))
    past = a.challenge("admin", "restart", "collector")["nonce"]
    ts[0] += 61
    with pytest.raises(h.Rejected) as e:
        a.submit("admin", "restart", "collector", past, "")
    assert e.value.status == 409
    submit(a, "restart", "collector")
    with pytest.raises(h.Rejected) as e:
        submit(a, "restart", "backend")
    assert e.value.status == 409
    gate.set()
    wait_job(a, "succeeded")
    assert runner.calls == [h.RESTART["collector"]]


def test_reboot_requires_typed_confirmation_and_changed_boot(tmp_path, runner):
    a = h.Agent(tmp_path, runner=runner, boot=lambda: "boot-1", delay=lambda _: None)
    nonce = a.challenge("admin", "reboot", "host")["nonce"]
    with pytest.raises(h.Rejected):
        a.submit("admin", "reboot", "host", nonce, "yes")
    assert not runner.calls
    a.submit("admin", "reboot", "host", nonce, "REBOOT")
    wait_job(a, "reboot_requested")
    for _ in range(100):
        if runner.calls:
            break
        time.sleep(.005)
    assert runner.calls == [("/usr/bin/systemctl", "--no-block", "reboot")]
    b = h.Agent(tmp_path, runner=runner, boot=lambda: "boot-2")
    assert b.jobs[-1]["state"] == "succeeded"
    assert len(runner.calls) == 1


def test_reboot_not_confirmed_if_boot_id_unchanged(tmp_path, runner):
    a = h.Agent(tmp_path, runner=runner, boot=lambda: "same", delay=lambda _: None)
    submit(a, "reboot", "host", "REBOOT")
    wait_job(a, "reboot_requested")
    b = h.Agent(tmp_path, runner=runner, boot=lambda: "same")
    assert b.jobs[-1]["state"] == "interrupted"


def test_failed_operation_reported(agent, runner):
    runner.failure = True
    submit(agent, "restart", "backend")
    assert wait_job(agent, "failed")["state"] == "failed"


def test_backup_contains_only_approved_files_and_same_operator_can_download(agent):
    result = submit(agent, "backup", "configuration")
    wait_job(agent, "succeeded")
    data = base64.b64decode(agent.download("admin", result["id"])["archive"])
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert set(z.namelist()) == {"xcache/cache/compose.yaml", "xcache/cache/storage.json", "manifest.json"}
        manifest = json.loads(z.read("manifest.json"))
        assert set(manifest["files"]) == {"xcache/cache/compose.yaml", "xcache/cache/storage.json"}
        assert all(len(digest) == 64 for digest in manifest["files"].values())
    for actor, ident in [("viewer", result["id"]), ("admin", "../../etc/passwd")]:
        with pytest.raises(h.Rejected):
            agent.download(actor, ident)
    assert all(".env" not in p and "authorized_keys" not in p for p in h.BACKUP_PATHS)
    assert not (agent.backups / (result["id"] + ".zip")).stat().st_mode & 0o077


def test_only_allowlisted_status_displayed(agent):
    result = agent.status("admin")
    assert result["containers"]["lancache"] == "running"
    assert "unrelated" not in result["containers"]
    assert result["units"]["xcache-lancache.service"] == "active"


def test_unknown_fields_refused(agent):
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"challenge","actor":"admin","action":"restart","target":"collector","command":"bash"})
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"status","actor":"admin\nnew log line"})


def request(headers=None):
    return Request({"type":"http", "headers":[(k.lower().encode(), v.encode()) for k,v in (headers or {}).items()]})


@pytest.fixture
def ops_env(monkeypatch):
    monkeypatch.setenv("XCACHE_OPS_RELAY","a"*64)
    monkeypatch.setenv("XCACHE_OPS_OPERATOR","admin")
    monkeypatch.setenv("XCACHE_OPS_ORIGIN","https://xcache.example")
    monkeypatch.delenv("XCACHE_OPS_ORIGINS",raising=False)
    return {"X-XCache-Relay":"a"*64,"X-XCache-Operator":"admin","Origin":"https://xcache.example","Host":"xcache.example",
            "X-XCache-Operation":"1","Content-Type":"application/json","Sec-Fetch-Site":"same-origin"}


def test_default_disabled(monkeypatch):
    monkeypatch.delenv("XCACHE_OPS_RELAY",raising=False)
    with pytest.raises(HTTPException) as e:
        appliance.status(request())
    assert e.value.status_code == 503


@pytest.mark.parametrize("key,value", [
    ("X-XCache-Relay","b"*64), ("X-XCache-Operator","viewer"), ("Origin","https://evil.example"),
    ("Sec-Fetch-Site","cross-site"), ("X-XCache-Operation",""), ("Content-Type","text/plain"),
])
def test_mutations_require_relay_operator_origin_and_custom_header(ops_env,key,value,monkeypatch):
    ops_env[key]=value
    monkeypatch.setattr(appliance,"relay",lambda *_: pytest.fail("Unauthorized host request"))
    with pytest.raises(HTTPException) as e:
        appliance.challenge(request(ops_env),appliance.Action(action="restart",target="collector"))
    assert e.value.status_code == 403


def test_read_status_requires_internal_relay(ops_env,monkeypatch):
    monkeypatch.setattr(appliance,"relay",lambda *_: pytest.fail("Unauthorized host request"))
    del ops_env["X-XCache-Relay"]
    with pytest.raises(HTTPException) as e:
        appliance.status(request(ops_env))
    assert e.value.status_code == 403


async def call(app, method, path, headers, body=None):
    """Call the actual ASGI route without introducing a test dependency."""
    parts=[]
    raw = json.dumps(body).encode() if body is not None else b""
    called=False
    async def receive():
        nonlocal called
        if not called:
            called=True
            return {"type":"http.request","body":raw,"more_body":False}
        return {"type":"http.disconnect"}
    async def send(message):
        parts.append(message)
    await app({"type":"http","asgi":{"version":"3.0"},"http_version":"1.1","method":method,
               "scheme":"https","path":path,"raw_path":path.encode(),"query_string":b"",
               "root_path":"","headers":[(k.lower().encode(),v.encode()) for k,v in headers.items()],
               "server":("localhost",443),"client":("127.0.0.1",12345)},receive,send)
    status=parts[0]["status"]
    data=b"".join(p.get("body",b"") for p in parts[1:])
    return status,data


def test_actual_api_to_agent_socket_with_mocked_host(agent,runner,tmp_path,ops_env,monkeypatch):
    monkeypatch.setattr(h,"UID",os.getuid())
    monkeypatch.setattr(h,"GID",os.getgid())
    sock=str(tmp_path/"test.sock")
    monkeypatch.setattr(appliance,"SOCKET",sock)
    app=FastAPI()
    app.include_router(appliance.router)
    try:
        server = socketserver.UnixStreamServer(sock,h.Handler)
    except PermissionError:
        pytest.skip("local sandbox disallows Unix sockets; this test runs on unrestricted CI")
    with server:
        server.agent=agent
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            status,data=asyncio.run(call(app,"GET","/api/appliance/status",ops_env))
            assert status==200 and json.loads(data)["available"]
            status,data=asyncio.run(call(app,"POST","/api/appliance/challenge",ops_env,
                                         {"action":"restart","target":"collector"}))
            assert status==200
            nonce=json.loads(data)["nonce"]
            args={"action":"restart","target":"collector","nonce":nonce,"confirmation":""}
            status,data=asyncio.run(call(app,"POST","/api/appliance/execute",ops_env,args))
            assert status==202
            wait_job(agent,"succeeded")
            status,_=asyncio.run(call(app,"POST","/api/appliance/execute",ops_env,args))
            assert status==409
            status,_=asyncio.run(call(app,"POST","/api/appliance/challenge",ops_env,
                                       {"action":"restart","target":"arbitrary shell"}))
            assert status==422
            status,_=asyncio.run(call(app,"POST","/api/appliance/challenge",ops_env,
                                       {"action":"restart","target":"host"}))
            assert status==400
            assert runner.calls[-1]==h.RESTART["collector"]
        finally:
            server.shutdown()
            thread.join(2)

def test_actual_asgi_routes_with_mocked_transport(agent, runner, ops_env, monkeypatch):
    app=FastAPI()
    app.include_router(appliance.router)
    def dispatch(data):
        try:
            return agent.dispatch(data)
        except h.Rejected as exc:
            raise HTTPException(exc.status, str(exc))
    monkeypatch.setattr(appliance, "relay", dispatch)
    status,data=asyncio.run(call(app,"POST","/api/appliance/challenge",ops_env,
                                 {"action":"backup","target":"configuration"}))
    assert status==200
    args={"action":"backup","target":"configuration","nonce":json.loads(data)["nonce"],"confirmation":""}
    status,data=asyncio.run(call(app,"POST","/api/appliance/execute",ops_env,args))
    assert status==202
    job=wait_job(agent,"succeeded")
    status,data=asyncio.run(call(app,"GET","/api/appliance/backups/"+job["id"],ops_env))
    assert status==200 and data.startswith(b"PK")
    status,_=asyncio.run(call(app,"POST","/api/appliance/execute",ops_env,args))
    assert status==409
    wrong_origin={**ops_env,"Origin":"https://other.example"}
    status,_=asyncio.run(call(app,"POST","/api/appliance/challenge",wrong_origin,
                              {"action":"reboot","target":"host"}))
    assert status==403


def test_update_inventory_independent_cached_sources_and_local_images():
    current = "sha256:" + "1"*64
    candidate = "sha256:" + "2"*64
    digest = "example/xcache@sha256:" + "3"*64
    calls=[]
    def run(argv, timeout):
        calls.append(argv)
        assert 0 < timeout <= 4
        if argv == ("/usr/bin/cat","/etc/os-release"):
            return SimpleNamespace(returncode=0,stdout='ID=ubuntu\nPRETTY_NAME="Ubuntu 24.04 LTS"\nVERSION_ID="24.04"\nSECRET=not-exposed\n')
        if argv == ("/usr/bin/apt","list","--upgradable"):
            return SimpleNamespace(returncode=0,stdout='Listing...\ncurl/noble-updates 2 amd64 [upgradable from: 1]\n')
        if argv[:3] == ("/usr/bin/docker","container","inspect"):
            if argv[-1] == "lancache":
                return SimpleNamespace(returncode=0,stdout=json.dumps("example/xcache:stable")+"\t"+json.dumps(current)+"\n")
            return SimpleNamespace(returncode=1,stdout="")
        assert argv[:3] == ("/usr/bin/docker","image","inspect")
        assert argv[-1] in (current,"example/xcache:stable")
        ident = current if argv[-1] == current else candidate
        return SimpleNamespace(returncode=0,stdout="\t".join(json.dumps(x) for x in (ident,[digest],"abc1234"))+"\n")
    result=h.update_inventory(run,now=lambda:123,index_timestamp=lambda:120)
    assert result["observed_at"]==123
    assert result["os"]=={"ID":"ubuntu","PRETTY_NAME":"Ubuntu 24.04 LTS","VERSION_ID":"24.04"}
    assert result["packages"]["count"]==1
    assert result["packages"]["items"][0]=={"package":"curl","installed":"1","candidate":"2","architecture":"amd64"}
    assert result["containers"][0]["running"]["id"]==current
    assert result["containers"][0]["running"]["revision"]=="abc1234"
    assert result["containers"][0]["local_candidate"]["id"]==candidate
    assert result["containers"][0]["state"]=="local-different"
    assert result["containers"][1]["state"]=="unavailable"
    assert not result["remote_images_checked"] and not result["release_checked"] and not result["apply_supported"]
    assert all("pull" not in argv and "upgrade" not in argv and "update" not in argv for argv in calls)


def test_update_inventory_absent_indexes_invalid_refs_and_probe_failures():
    calls=[]
    def run(argv,timeout):
        calls.append(argv)
        if argv[:3]==("/usr/bin/docker","container","inspect"):
            return SimpleNamespace(returncode=0,stdout=json.dumps("--flag")+"\t"+json.dumps("sha256:"+"1"*64)+"\n")
        raise OSError("unavailable")
    result=h.update_inventory(run,index_timestamp=lambda:None)
    assert result["packages"]["state"]=="unavailable" and result["packages"]["count"] is None
    assert all(row["state"]=="unavailable" for row in result["containers"])
    assert result["os"] is None
    assert not any(argv[0]=="/usr/bin/apt" or "image" in argv for argv in calls)


def test_update_inventory_agent_cache_and_fixed_request(agent,monkeypatch):
    calls=[]
    def fake(*args):
        calls.append(args)
        return {"apply_supported":False}
    monkeypatch.setattr(h,"update_inventory",fake)
    assert agent.dispatch({"op":"updates_status","actor":"admin"})["apply_supported"] is False
    assert agent.dispatch({"op":"updates_status","actor":"admin"})["apply_supported"] is False
    assert len(calls)==1
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"updates_status","actor":"admin","command":"apt upgrade"})
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"updates_execute","actor":"admin"})


def test_update_inventory_route_auth_and_read_only(ops_env,monkeypatch):
    app=FastAPI()
    app.include_router(appliance.router)
    calls=[]
    def relay(data):
        calls.append(data)
        return {"apply_supported":False}
    monkeypatch.setattr(appliance,"relay",relay)
    path="/api/appliance/updates/status"
    invalid={**ops_env,"X-XCache-Relay":"b"*64}
    status,_=asyncio.run(call(app,"GET",path,invalid))
    assert status==403 and not calls
    status,data=asyncio.run(call(app,"GET",path,ops_env))
    assert status==200 and json.loads(data)=={"apply_supported":False}
    assert calls==[{"op":"updates_status","actor":"admin"}]
    status,_=asyncio.run(call(app,"POST","/api/appliance/updates/execute",ops_env,{}))
    assert status==404 and len(calls)==1

def test_update_refresh_is_explicit_actor_bound_and_serialized(agent,runner,monkeypatch):
    monkeypatch.setattr(h,"update_refresh_ready",lambda runner:True)
    actor="admin"
    nonce=agent.dispatch({"op":"updates_challenge","actor":actor})["nonce"]
    assert runner.calls==[]
    request={"op":"updates_refresh","actor":actor,"nonce":nonce,"confirmation":"REFRESH"}
    for illegal in ({**request,"actor":"other"},{**request,"confirmation":"UPGRADE"},{**request,"command":"apt upgrade"}):
        with pytest.raises(h.Rejected):
            agent.dispatch(illegal)
    job=agent.dispatch(request)
    assert wait_job(agent,"succeeded")["id"]==job["id"]
    assert runner.calls==[h.UPDATE_REFRESH]
    with pytest.raises(h.Rejected):
        agent.dispatch(request)
    assert agent.update_snapshot is None


def test_update_refresh_worker_absent_and_simulation_do_not_apply(agent,runner,monkeypatch):
    monkeypatch.setattr(h,"update_refresh_ready",lambda runner:False)
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"updates_challenge","actor":"admin"})
    assert not runner.calls
    calls=[]
    def run(argv,timeout):
        calls.append(argv)
        return SimpleNamespace(returncode=0,stdout="Inst curl [1] (2 Ubuntu:24.04 [amd64])\nInst linux-image-generic [1] (2 Ubuntu:24.04 [amd64])\n")
    plan=h.update_upgrade_preview(run)
    assert plan["state"]=="simulated" and plan["count"]==1 and plan["protected_count"]==0 and plan["kernel_count"]==1
    assert not plan["apply_supported"] and calls==[h.UPDATE_SIMULATE]
    rejected=h.update_upgrade_preview(lambda *a,**kw:SimpleNamespace(returncode=0,stdout="Remv essential [1]\n"))
    assert rejected["state"]=="unavailable" and not rejected["apply_supported"]


def test_update_worker_whitelisted_source_files():
    from pathlib import Path
    root=Path(h.__file__).parent
    assert (root/"xcache-apt-refresh.service").read_bytes()==h.UPDATE_UNIT_BYTES
    assert (root/"apt-refresh.conf").read_bytes()==h.UPDATE_CONF_BYTES
    assert h.UPDATE_REFRESH==("/usr/bin/systemctl","start","xcache-apt-refresh.service")
    assert b"ProtectSystem=strict" in h.UPDATE_UNIT_BYTES
    assert b"NoNewPrivileges=yes" in h.UPDATE_UNIT_BYTES
    assert b"User=root" not in h.UPDATE_UNIT_BYTES and b"Group=root" not in h.UPDATE_UNIT_BYTES
    assert b"update\n" in h.UPDATE_UNIT_BYTES
    assert b"upgrade" not in h.UPDATE_UNIT_BYTES


def test_update_routes_require_admin_origin_and_only_fixed_action(ops_env,monkeypatch):
    app=FastAPI();app.include_router(appliance.router)
    calls=[]
    def relay(data):
        calls.append(data);return {"nonce":"a"*64}
    monkeypatch.setattr(appliance,"relay",relay)
    base="/api/appliance/updates/"
    status,_=asyncio.run(call(app,"POST",base+"challenge",{**ops_env,"Origin":"https://other.example"},{}))
    assert status==403 and not calls
    status,_=asyncio.run(call(app,"POST",base+"challenge",ops_env,{}))
    assert status==200 and calls[-1]=={"op":"updates_challenge","actor":"admin"}
    status,_=asyncio.run(call(app,"POST",base+"refresh",ops_env,{"nonce":"a"*64,"confirmation":"REFRESH","command":"apt upgrade"}))
    assert status==422 and len(calls)==1
    status,_=asyncio.run(call(app,"POST",base+"refresh",ops_env,{"nonce":"a"*64,"confirmation":"REFRESH"}))
    assert status==202 and calls[-1]=={"op":"updates_refresh","actor":"admin","nonce":"a"*64,"confirmation":"REFRESH"}

def test_information_real_fields_and_unknowns():
    import json
    from types import SimpleNamespace
    def run(argv,timeout):
        if argv==("/usr/bin/cat","/etc/os-release"):value='PRETTY_NAME="Ubuntu 24.04 LTS"\nVERSION_ID="24.04"\nSECRET=not-exposed'
        elif argv==("/usr/bin/cat","/proc/cpuinfo"):value="processor : 0\nmodel name : Xeon\nprocessor : 1\nmodel name : Xeon"
        elif argv==("/usr/bin/cat","/proc/meminfo"):value="MemTotal: 1048576 kB"
        elif argv==("/usr/bin/cat","/proc/uptime"):value="100.12 20"
        elif argv[:2]==("/usr/bin/timedatectl","show"):value="Timezone=Asia/Tehran\nNTPSynchronized=yes"
        elif argv==("/usr/sbin/ip","-j","route","show","default"):value=json.dumps([{"dst":"default","dev":"fixture0","gateway":"192.0.2.1"}])
        elif argv==("/usr/sbin/ip","-j","address","show"):value=json.dumps([{"ifname":"fixture0","address":"00:11:22:33:44:55","addr_info":[{"local":"192.0.2.2","prefixlen":24}]},{"ifname":"other","addr_info":[{"local":"198.51.100.1","prefixlen":24}]}])
        elif argv==("/usr/sbin/ethtool","-i","fixture0"):value="driver: vmxnet3"
        elif argv==("/usr/bin/cat","/etc/resolv.conf"):value="search example.test\nnameserver 127.0.0.53"
        elif argv[-1]=="lancache":value=json.dumps({"80/tcp":[{"HostIp":"192.0.2.2","HostPort":"80"}]})
        elif argv[-1]=="lancache-analytics-backend-1":value=json.dumps("abc1234")
        else: return SimpleNamespace(returncode=1,stdout="")
        return SimpleNamespace(returncode=0,stdout=value)
    data=h.host_information(run,now=lambda:1000)
    assert data["timezone"]=="Asia/Tehran" and data["clock_synced"] is True
    assert data["os"]=="Ubuntu 24.04 LTS" and data["logical_cpus"]==2
    assert data["memory_bytes"]==1073741824 and data["boot_time"]==899
    assert data["primary_interface"]=="fixture0" and data["addresses"]==["192.0.2.2/24"]
    assert data["driver"]=="vmxnet3" and data["resolver_addresses"]==["127.0.0.53"]
    assert data["cache_bindings"]==[{"address":"192.0.2.2","port":80,"container_port":"80/tcp"}]
    assert data["backend_revision"]=="abc1234" and data["frontend_revision"] is None
    assert "secret" not in json.dumps(data).lower()
    assert h.host_information(lambda *a,**k:SimpleNamespace(returncode=1,stdout=""))["timezone"] is None


def test_information_route_secure_and_no_mutation(ops_env,monkeypatch):
    app=FastAPI();app.include_router(appliance.router)
    calls=[]
    def relay(data):
        calls.append(data);return {"timezone":"Asia/Tehran"}
    monkeypatch.setattr(appliance,"relay",relay)
    path="/api/appliance/information"
    status,_=asyncio.run(call(app,"GET",path,{**ops_env,"X-XCache-Relay":"b"*64}))
    assert status==403 and not calls
    status,_=asyncio.run(call(app,"GET",path,ops_env))
    assert status==200 and calls==[{"op":"information","actor":"admin"}]
    status,_=asyncio.run(call(app,"POST",path,ops_env,{}))
    assert status==405 and len(calls)==1

def test_shutdown_fixed_command_requires_both_actor_bound_confirmations(tmp_path,runner,monkeypatch):
    a=h.Agent(tmp_path,runner=runner,boot=lambda:"boot-1",delay=lambda _:None)
    monkeypatch.setattr(a,"shutdown_ready",lambda:True)
    with pytest.raises(h.Rejected):
        a.challenge("admin","shutdown","host")
    nonce=a.dispatch({"op":"shutdown_challenge","actor":"admin"})["nonce"]
    req={"op":"shutdown_execute","actor":"admin","nonce":nonce,"confirmation":"SHUTDOWN","out_of_band":True}
    for bad in ({**req,"confirmation":"REBOOT"},{**req,"out_of_band":False},{**req,"out_of_band":1},{**req,"actor":"other"},{**req,"command":"poweroff -f"}):
        with pytest.raises(h.Rejected):
            a.dispatch(bad)
    assert not runner.calls
    job=a.dispatch(req)
    assert wait_job(a,"shutdown_requested")["id"]==job["id"]
    for _ in range(100):
        if runner.calls:break
        time.sleep(.005)
    assert runner.calls==[("/usr/bin/systemctl","--no-block","poweroff")]
    with pytest.raises(h.Rejected):
        a.dispatch(req)
    with pytest.raises(h.Rejected):
        submit(a,"restart","collector")
    # Changed boot does not prove a full power-off. Reconciliation never claims success.
    after=h.Agent(tmp_path,runner=runner,boot=lambda:"boot-2")
    assert after.jobs[-1]["state"]=="interrupted"
    assert after.jobs[-1]["power_state"]=="boot_changed_after_request"


def test_shutdown_unavailable_without_root_opt_in_or_guard(agent,runner,monkeypatch):
    monkeypatch.setattr(h,"safe_read",lambda p: b"bad")
    monkeypatch.setattr(agent,"power_profile_ready",lambda:True)
    assert not agent.shutdown_ready()
    monkeypatch.setattr(h,"safe_read",lambda p:h.POWEROFF_MARKER)
    monkeypatch.setattr(agent,"power_profile_ready",lambda:False)
    assert not agent.shutdown_ready()
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"shutdown_challenge","actor":"admin"})
    assert not runner.calls


def test_shutdown_api_secure_and_two_confirmations(ops_env,monkeypatch):
    app=FastAPI();app.include_router(appliance.router)
    calls=[]
    def relay(data):
        calls.append(data);return {"nonce":"a"*64}
    monkeypatch.setattr(appliance,"relay",relay)
    base="/api/appliance/power/"
    status,_=asyncio.run(call(app,"POST",base+"challenge",{**ops_env,"Origin":"https://other.example"},{}))
    assert status==403 and not calls
    status,_=asyncio.run(call(app,"POST",base+"challenge",ops_env,{}))
    assert status==200 and calls[-1]=={"op":"shutdown_challenge","actor":"admin"}
    body={"nonce":"a"*64,"confirmation":"SHUTDOWN","out_of_band":False}
    status,_=asyncio.run(call(app,"POST",base+"shutdown",ops_env,body))
    assert status==400 and len(calls)==1
    body["out_of_band"]=True
    status,_=asyncio.run(call(app,"POST",base+"shutdown",ops_env,body))
    assert status==202 and calls[-1]=={"op":"shutdown_execute","actor":"admin",**body}


def test_timezone_change_uses_host_list_nonce_and_verified_result(tmp_path):
    current=["UTC"]; writes=[]
    def runner(argv,timeout):
        if argv==h.TZ_LIST: return SimpleNamespace(returncode=0,stdout="UTC\nAsia/Tehran\nEurope/Berlin\n")
        if argv==h.TZ_CURRENT: return SimpleNamespace(returncode=0,stdout=current[0]+"\n")
        if argv[:2]==h.TZ_SET:
            writes.append(argv); current[0]=argv[2]
            return SimpleNamespace(returncode=0,stdout="")
        raise AssertionError(argv)
    a=h.Agent(tmp_path,runner=runner,boot=lambda:"boot-1",delay=lambda _:None)
    assert a.dispatch({"op":"timezone_status","actor":"admin"})["zones"]==["Asia/Tehran","Europe/Berlin","UTC"]
    for zone in ("../../etc/passwd","--help","Asia/Tehran; reboot","Fake/Zone","UTC"):
        with pytest.raises(h.Rejected):
            a.dispatch({"op":"timezone_challenge","actor":"admin","timezone":zone})
    plan=a.dispatch({"op":"timezone_challenge","actor":"admin","timezone":"Asia/Tehran"})
    req={"op":"timezone_execute","actor":"admin","timezone":"Asia/Tehran","nonce":plan["nonce"],"confirmation":"CHANGE"}
    for bad in ({**req,"actor":"other"},{**req,"timezone":"Europe/Berlin"},{**req,"confirmation":"SHUTDOWN"},{**req,"command":"date -s"}):
        with pytest.raises(h.Rejected):a.dispatch(bad)
    assert not writes
    a.dispatch(req)
    job=wait_job(a,"succeeded")
    assert job["previous_timezone"]=="UTC" and job["result"]=={"verified":True,"timezone":"Asia/Tehran"}
    assert writes==[(*h.TZ_SET,"Asia/Tehran")]
    with pytest.raises(h.Rejected):a.dispatch(req)
    plan=a.timezone_challenge("admin","Europe/Berlin")
    current[0]="UTC" # Out-of-band change invalidates the preview.
    a.timezone_submit("admin","Europe/Berlin",plan["nonce"],"CHANGE")
    wait_job(a,"failed")
    assert writes==[(*h.TZ_SET,"Asia/Tehran")]
    assert a.timezone_status("another")["job"] is None


def test_timezone_api_same_origin_and_strict_body(ops_env,monkeypatch):
    app=FastAPI();app.include_router(appliance.router)
    calls=[]
    def relay(data):
        calls.append(data);return {"nonce":"a"*64}
    monkeypatch.setattr(appliance,"relay",relay)
    base="/api/appliance/information/"
    status,_=asyncio.run(call(app,"GET",base+"timezones",{**ops_env,"X-XCache-Relay":"b"*64}))
    assert status==403 and not calls
    status,_=asyncio.run(call(app,"GET",base+"timezones",ops_env))
    assert status==200 and calls[-1]=={"op":"timezone_status","actor":"admin"}
    body={"timezone":"Asia/Tehran"}
    status,_=asyncio.run(call(app,"POST",base+"timezone/challenge",{**ops_env,"Origin":"https://other.example"},body))
    assert status==403 and len(calls)==1
    status,_=asyncio.run(call(app,"POST",base+"timezone/challenge",ops_env,body))
    assert status==200 and calls[-1]=={"op":"timezone_challenge","actor":"admin",**body}
    req={**body,"nonce":"a"*64,"confirmation":"CHANGE"}
    status,_=asyncio.run(call(app,"POST",base+"timezone/execute",ops_env,{**req,"command":"date -s"}))
    assert status==422 and len(calls)==2
    status,_=asyncio.run(call(app,"POST",base+"timezone/execute",ops_env,req))
    assert status==202 and calls[-1]=={"op":"timezone_execute","actor":"admin",**req}

def test_frontend_worker_is_opt_in_hash_bound_and_actor_bound(agent,runner,monkeypatch):
    from pathlib import Path
    worker=Path(h.__file__).parent/"frontend-update.py"
    assert h.digest(worker.read_bytes())==h.FRONTEND_UPDATE_SHA
    monkeypatch.setattr(h,"frontend_worker_status",lambda _:{"supported":True,"plan_sha":"a"*64,"job":None})
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"frontend_update_challenge","actor":"admin"})
    assert not runner.calls
    monkeypatch.setattr(agent,"frontend_update_supported",True)
    monkeypatch.setattr(agent,"power_profile_ready",lambda:True)
    nonce=agent.dispatch({"op":"frontend_update_challenge","actor":"admin"})["nonce"]
    body={"op":"frontend_update_execute","actor":"admin","nonce":nonce,"confirmation":"UPDATE","out_of_band":True}
    for bad in ({**body,"actor":"other"},{**body,"out_of_band":False},{**body,"out_of_band":1},
                {**body,"confirmation":"REFRESH"},{**body,"target":"lancache"},{**body,"image":"unreviewed:latest"}):
        with pytest.raises(h.Rejected):
            agent.dispatch(bad)
    monkeypatch.setattr(h,"frontend_worker_status",lambda _:{"supported":True,"plan_sha":"b"*64,"job":None})
    with pytest.raises(h.Rejected):
        agent.dispatch(body)
    assert not runner.calls
    monkeypatch.setattr(h,"frontend_worker_status",lambda _:{"supported":True,"plan_sha":"a"*64,"job":None})
    job=agent.dispatch(body)
    assert wait_job(agent,"succeeded")["id"]==job["id"]
    assert runner.calls==[("/usr/bin/python3","-I",h.FRONTEND_UPDATE_HELPER,"--apply","a"*64,job["id"])]
    with pytest.raises(h.Rejected):
        agent.dispatch(body)
    monkeypatch.setattr(h,"frontend_worker_status",lambda _:{"supported":False,"plan_sha":None,"job":{"id":job["id"],"phase":"completed"}})
    monkeypatch.setattr(h,"update_inventory",lambda *a,**kw:{"apply_supported":False})
    status=agent.dispatch({"op":"updates_status","actor":"admin"})
    assert status["frontend_update_job"]["phase"]=="completed"
    assert status["frontend_update_supported"] is False
    assert agent.dispatch({"op":"updates_status","actor":"another"})["frontend_update_job"] is None


def test_frontend_update_secure_routes_no_caller_image_or_target(ops_env,monkeypatch):
    app=FastAPI();app.include_router(appliance.router)
    calls=[]
    def relay(data):
        calls.append(data);return {"nonce":"a"*64}
    monkeypatch.setattr(appliance,"relay",relay)
    path="/api/appliance/updates/frontend/"
    status,_=asyncio.run(call(app,"POST",path+"challenge",{**ops_env,"Origin":"https://other.example"},{}))
    assert status==403 and not calls
    status,_=asyncio.run(call(app,"POST",path+"challenge",ops_env,{}))
    assert status==200 and calls[-1]=={"op":"frontend_update_challenge","actor":"admin"}
    body={"nonce":"a"*64,"confirmation":"UPDATE","out_of_band":True}
    for field in ("target","image","command"):
        status,_=asyncio.run(call(app,"POST",path+"execute",ops_env,{**body,field:"lancache"}))
        assert status==422 and len(calls)==1
    status,_=asyncio.run(call(app,"POST",path+"execute",ops_env,{**body,"out_of_band":False}))
    assert status==400 and len(calls)==1
    status,_=asyncio.run(call(app,"POST",path+"execute",ops_env,body))
    assert status==202 and calls[-1]=={"op":"frontend_update_execute","actor":"admin",**body}

def test_prepare_disk_requires_actor_bound_review_and_exact_root_payload(tmp_path):
    calls=[]
    fields={"identity":"wwn-0x1234","device":"/dev/sdc","size_bytes":1073741824,"filesystem":"xfs"}
    confirmation="PREPARE wwn-0x1234"
    def helper(kind,payload,timeout=16):
        assert kind=="prepare"
        calls.append(payload.copy())
        if payload=={"op":"status"}:
            return {"schema":1,"ok":True,"status":{"available":True,"reason":"Approved.",**fields}}
        if payload=={"op":"preview"}:
            return {"schema":1,"ok":True,"preview":{"action":"prepare-disk","token":"a"*64,"confirmation":confirmation,
                                                    "expires_in":120,**fields}}
        assert payload=={"op":"apply","token":"a"*64,"confirmation":confirmation}
        return {"schema":1,"ok":True,"result":{"verified":True,"cache_enrolled":False,"filesystem":"xfs",
                "uuid":"12345678-0000-0000-0000-000000000001","mount":"/mnt/xcache-prepared/12345678-0000-0000-0000-000000000001"}}
    a=h.Agent(tmp_path,admin_ready=lambda k:k=="prepare",admin_runner=helper,delay=lambda _:None,boot=lambda:"boot-1")
    assert a.dispatch({"op":"storage_prepare_status","actor":"admin"})["available"]
    with pytest.raises(h.Rejected):
        a.dispatch({"op":"storage_prepare_preview","actor":"admin","device":"/dev/sda"})
    p=a.dispatch({"op":"storage_prepare_preview","actor":"admin"})
    assert "token" not in p and p["confirmation"]==confirmation
    request={"op":"storage_prepare_execute","actor":"other","nonce":p["nonce"],"confirmation":confirmation}
    with pytest.raises(h.Rejected): a.dispatch(request)
    with pytest.raises(h.Rejected): a.dispatch(request|{"actor":"admin","confirmation":"PREPARE wwn-wrong"})
    with pytest.raises(h.Rejected): a.dispatch(request|{"actor":"admin"})
    p=a.storage_prepare_preview("admin")
    result=a.storage_prepare_submit("admin",p["nonce"],confirmation)
    assert wait_job(a,"succeeded")["id"]==result["id"]
    assert a.jobs[-1]["result"]["cache_enrolled"] is False
    assert [r["op"] for r in calls]==["status","preview","preview","apply"]
    with pytest.raises(h.Rejected): a.storage_prepare_submit("admin",p["nonce"],confirmation)


def test_prepare_disk_routes_are_mutation_authorized_and_no_arbitrary_disk(ops_env,monkeypatch):
    app=FastAPI()
    app.include_router(appliance.router)
    calls=[]
    monkeypatch.setattr(appliance,"relay",lambda data:calls.append(data) or {"available":False})
    path="/api/appliance/storage/prepare/"
    invalid={**ops_env,"X-XCache-Relay":"b"*64}
    status,_=asyncio.run(call(app,"GET",path+"status",invalid))
    assert status==403 and not calls
    status,_=asyncio.run(call(app,"POST",path+"preview",invalid,{}))
    assert status==403 and not calls
    status,_=asyncio.run(call(app,"POST",path+"preview",ops_env,{"device":"/dev/sda"}))
    assert status==422 and not calls
    status,_=asyncio.run(call(app,"POST",path+"preview",ops_env,{}))
    assert status==200 and calls==[{"op":"storage_prepare_preview","actor":"admin"}]
    body={"nonce":"a"*64,"confirmation":"PREPARE wwn-0x1234"}
    status,_=asyncio.run(call(app,"POST",path+"execute",invalid,body))
    assert status==403 and len(calls)==1
    status,_=asyncio.run(call(app,"POST",path+"execute",ops_env,body|{"device":"/dev/sda"}))
    assert status==422 and len(calls)==1
    status,_=asyncio.run(call(app,"POST",path+"execute",ops_env,body))
    assert status==202 and calls[-1]=={"op":"storage_prepare_execute","actor":"admin",**body}


def test_prepare_worker_uses_fixed_systemd_unit_and_does_not_retry(tmp_path,monkeypatch):
    from pathlib import Path
    assert h.digest((Path(__file__).parents[1]/"appliance/xcache-disk-prepare.service").read_bytes())==h.PREPARE_UNIT_SHA
    monkeypatch.setattr(h,"PREPARE_SPOOL",tmp_path)
    monkeypatch.setattr(h,"prepare_worker_ready",lambda:True)
    real_lstat=Path.lstat
    def lstat(path):
        actual=real_lstat(path)
        if path==tmp_path:
            return SimpleNamespace(st_uid=0,st_mode=actual.st_mode)
        return actual
    monkeypatch.setattr(Path,"lstat",lstat)
    calls=[]; fail=[False]
    def command(argv,timeout=90):
        calls.append(argv)
        if argv==("/usr/bin/systemctl","show",h.PREPARE_WORKER,"-p","ActiveState","--value"):
            return SimpleNamespace(returncode=0,stdout="inactive\n")
        assert argv==("/usr/bin/systemctl","start","--wait",h.PREPARE_WORKER)
        request=tmp_path/"disk-preparation-request.json"
        if fail[0]:
            return SimpleNamespace(returncode=1,stdout="")
        data=json.loads(request.read_text())
        assert data["payload"]=={"op":"status"}
        request.unlink()
        h.atomic_file(tmp_path/"disk-preparation-response.json",json.dumps({"request_id":data["request_id"],"reply":{"schema":1,"ok":True}}).encode())
        return SimpleNamespace(returncode=0,stdout="")
    monkeypatch.setattr(h,"command",command)
    assert h.prepare_worker_request({"op":"status"})=={"schema":1,"ok":True}
    assert not list(tmp_path.iterdir())
    fail[0]=True
    with pytest.raises(h.Rejected): h.prepare_worker_request({"op":"status"})
    assert (tmp_path/"disk-preparation-request.json").exists()
    with pytest.raises(h.Rejected): h.prepare_worker_request({"op":"status"})
    assert sum(argv[2]=="--wait" for argv in calls if len(argv)>2)==2

def test_os_upgrade_pins_actor_plan_and_worker_result(agent,runner,monkeypatch):
    from pathlib import Path
    assert h.digest((Path(h.__file__).parent/"os-upgrade.py").read_bytes())==h.OS_UPGRADE_HELPER_SHA
    assert h.digest((Path(h.__file__).parent/"xcache-os-upgrade.service").read_bytes())==h.OS_UPGRADE_UNIT_SHA
    observed={"supported":False,"plan_sha":None,"packages":[],"expires":None,"job":None,
              "busy":False,"recovery_required":False}
    monkeypatch.setattr(h,"os_worker_status",lambda _:dict(observed))
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"os_upgrade_challenge","actor":"admin"})
    observed.update(supported=True,plan_sha="a"*64,packages=[{"name":"curl","from":"1","to":"2","arch":"amd64"}],
                    expires=int(time.time())+600)
    monkeypatch.setattr(agent,"power_profile_ready",lambda:True)
    req={"op":"os_upgrade_execute","actor":"admin","nonce":agent.dispatch({"op":"os_upgrade_challenge","actor":"admin"})["nonce"],
         "confirmation":"UPDATE","out_of_band":True}
    for bad in ({**req,"actor":"other"},{**req,"confirmation":"REFRESH"},{**req,"out_of_band":False},
                {**req,"out_of_band":1},{**req,"package":"curl"},{**req,"command":"apt upgrade"}):
        with pytest.raises(h.Rejected):
            agent.dispatch(bad)
    observed["plan_sha"]="b"*64
    with pytest.raises(h.Rejected):agent.dispatch(req)
    assert not runner.calls
    req["nonce"]=agent.dispatch({"op":"os_upgrade_challenge","actor":"admin"})["nonce"]
    agent_runner=agent.runner
    def execute(argv,timeout=90):
        assert argv==h.OS_UPGRADE_START
        activation=json.loads((agent.state/"os-upgrade-activation.json").read_text())
        assert activation["plan_sha"]=="b"*64 and h.IDENT.fullmatch(activation["id"])
        (agent.state/"os-upgrade-activation.json").unlink()
        observed.update(job={"id":activation["id"],"phase":"completed","percent":100},supported=False)
        return agent_runner(argv,timeout)
    agent.runner=execute
    job=agent.dispatch(req)
    assert wait_job(agent,"succeeded")["id"]==job["id"]
    result=agent.os_upgrade_status("admin")["job"]
    assert result["phase"]=="completed" and result["percent"]==100 and result["result"]["verified"]
    # Durable result reconciles a matching interrupted agent record.
    agent.jobs[-1]["state"]="interrupted"; agent.persist()
    assert agent.os_upgrade_status("admin")["job"]["state"]=="succeeded"
    assert json.loads((agent.state/"jobs.json").read_text())[-1]["state"]=="succeeded"
    assert agent.os_upgrade_status("other")["job"] is None
    with pytest.raises(h.Rejected):agent.dispatch(req)
    assert runner.calls==[h.OS_UPGRADE_START]
    # An agent restart must not allow unrelated service mutations during an
    # actual independent worker operation or its unresolved external recovery.
    observed.update(busy=True,recovery_required=False)
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"challenge","actor":"admin","action":"restart","target":"frontend"})
    observed.update(busy=False,recovery_required=True)
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"challenge","actor":"admin","action":"restart","target":"frontend"})


def test_os_upgrade_secure_api_no_package_or_command_parameters(ops_env,monkeypatch):
    app=FastAPI();app.include_router(appliance.router)
    calls=[]
    def relay(data):
        calls.append(data);return {"nonce":"a"*64}
    monkeypatch.setattr(appliance,"relay",relay)
    path="/api/appliance/updates/os/"
    status,_=asyncio.run(call(app,"GET",path+"status",{**ops_env,"X-XCache-Relay":"b"*64}))
    assert status==403 and not calls
    status,_=asyncio.run(call(app,"GET",path+"status",ops_env))
    assert status==200 and calls[-1]=={"op":"os_upgrade_status","actor":"admin"}
    status,_=asyncio.run(call(app,"POST",path+"challenge",{**ops_env,"Origin":"https://other.example"},{}))
    assert status==403 and len(calls)==1
    status,_=asyncio.run(call(app,"POST",path+"challenge",ops_env,{}))
    assert status==200 and calls[-1]=={"op":"os_upgrade_challenge","actor":"admin"}
    body={"nonce":"a"*64,"confirmation":"UPDATE","out_of_band":True}
    for field in ("package","version","command","source"):
        status,_=asyncio.run(call(app,"POST",path+"execute",ops_env,{**body,field:"curl"}))
        assert status==422 and len(calls)==2
    status,_=asyncio.run(call(app,"POST",path+"execute",ops_env,{**body,"out_of_band":False}))
    assert status==400 and len(calls)==2
    status,_=asyncio.run(call(app,"POST",path+"execute",ops_env,body))
    assert status==202 and calls[-1]=={"op":"os_upgrade_execute","actor":"admin",**body}

def test_kernel_separated_and_actual_running_pending_versions():
    def run(argv,timeout):
        if argv==("/usr/bin/uname","-r"):
            return SimpleNamespace(returncode=0,stdout="6.8.0-10-generic\n")
        if argv[:2]==("/usr/bin/dpkg-query","-W"):
            return SimpleNamespace(returncode=0,stdout="installed\tlinux-image-6.8.0-10-generic\t6.8.0-10.10\ninstalled\tlinux-image-6.8.0-11-generic\t6.8.0-11.11\n")
        if argv==("/usr/bin/test","-e","/run/reboot-required"):
            return SimpleNamespace(returncode=0,stdout="")
        if argv==("/usr/bin/cat","/run/reboot-required.pkgs"):
            return SimpleNamespace(returncode=0,stdout="linux-image-6.8.0-11-generic\n")
        if argv==("/usr/bin/apt","list","--upgradable"):
            return SimpleNamespace(returncode=0,stdout="Listing...\ncurl/noble-updates 2 amd64 [upgradable from: 1]\nlinux-image-generic/noble-updates 6.8.0.12.12 amd64 [upgradable from: 6.8.0.11.11]\n")
        return SimpleNamespace(returncode=1,stdout="")
    data=h.update_inventory(run,now=lambda:123,index_timestamp=lambda:120)
    assert data["packages"]["count"]==1 and data["packages"]["items"][0]["package"]=="curl"
    k=data["kernel"]
    assert k["running"]=="6.8.0-10-generic" and len(k["installed_images"])==2
    assert [row["running"] for row in k["installed_images"]]==[True,False]
    assert k["candidate_count"]==1 and k["candidates"][0]["candidate"]=="6.8.0.12.12"
    assert k["reboot_required"] and k["kernel_reboot_requested"] and not k["apply_supported"]


def test_read_only_refresh_retry_failed_but_not_running(monkeypatch):
    monkeypatch.setattr(h,"safe_read",lambda p:h.UPDATE_UNIT_BYTES if str(p)==h.UPDATE_UNIT_FILE else h.UPDATE_CONF_BYTES)
    def runner(state):
        return lambda *a,**kw: SimpleNamespace(returncode=0,stdout="LoadState=loaded\nFragmentPath="+h.UPDATE_UNIT_FILE+"\nDropInPaths=\nActiveState="+state+"\n")
    assert h.update_refresh_ready(runner("inactive"))
    assert h.update_refresh_ready(runner("failed"))
    assert not h.update_refresh_ready(runner("active"))
    assert not h.update_refresh_ready(runner("activating"))

def test_product_release_match_only_authenticated_operator(ops_env,monkeypatch):
    app=FastAPI();app.include_router(appliance.router)
    calls=[]
    monkeypatch.setattr(appliance,"relay",lambda data: calls.append(data) or {"containers":[]})
    monkeypatch.setattr(appliance.release_cache,"check",lambda inventory,force=False: {"state":"not-published","force":force})
    path="/api/appliance/product-release/"
    status,_=asyncio.run(call(app,"POST",path+"check",{**ops_env,"Origin":"https://other.example"},{}))
    assert status==403 and not calls
    status,_=asyncio.run(call(app,"POST",path+"check",ops_env,{"url":"https://evil.example"}))
    assert status==422 and not calls
    status,_=asyncio.run(call(app,"GET",path+"status",ops_env))
    assert status==200 and calls[-1]=={"op":"product_release_identity","actor":"admin"}
    status,_=asyncio.run(call(app,"POST",path+"check",ops_env,{}))
    assert status==200 and calls[-1]=={"op":"product_release_identity","actor":"admin"}


def test_policy_update_worker_pins_actor_scope_and_one_use(agent,runner,monkeypatch):
    from pathlib import Path
    assert h.digest((Path(h.__file__).parent/"os-policy-update.py").read_bytes())==h.POLICY_UPDATE_HELPER_SHA
    for unit,pin in h.POLICY_UPDATE_UNITS.values():
        assert h.digest((Path(h.__file__).parent/unit).read_bytes())==pin
    observed={"supported":False,"kernel_supported":False,"policy_sha":None,"plans":{},
              "job":None,"busy":False,"recovery_required":False}
    monkeypatch.setattr(h,"policy_worker_status",lambda _:dict(observed))
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"policy_update_challenge","actor":"admin","kind":"routine","action":"prepare"})
    monkeypatch.setattr(agent,"power_profile_ready",lambda:True)
    observed.update(supported=True,policy_sha="a"*64)
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"policy_update_challenge","actor":"admin","kind":"kernel","action":"prepare"})
    challenge={"op":"policy_update_challenge","actor":"admin","kind":"routine","action":"prepare"}
    req={"op":"policy_update_execute","actor":"admin","kind":"routine","action":"prepare",
         "nonce":agent.dispatch(challenge)["nonce"],"confirmation":"REVIEW","out_of_band":False}
    for bad in ({**req,"actor":"other"},{**req,"confirmation":"UPDATE"},{**req,"out_of_band":True},
                {**req,"package":"curl"},{**req,"kind":"kernel"}):
        with pytest.raises(h.Rejected):agent.dispatch(bad)
    assert not runner.calls
    old_runner=agent.runner
    def execute(argv,timeout=90):
        activation=json.loads((agent.state/"os-policy-activation.json").read_text())
        assert argv==("/usr/bin/systemctl","start",h.POLICY_UPDATE_UNITS[(activation["kind"],activation["action"])][0])
        assert activation["pin"]==("a"*64 if activation["action"]=="prepare" else "b"*64)
        (agent.state/"os-policy-activation.json").unlink()
        observed["job"]={"id":activation["id"],"kind":activation["kind"],"action":activation["action"],
                         "phase":"completed","percent":100,"updated_at":int(time.time()),"reboot_required":False}
        if activation["action"]=="prepare":
            observed["plans"]={"routine":{"pin":"b"*64,"count":1,"deferred":2,"expires":int(time.time())+600,
                "items":[{"name":"curl","arch":"amd64","from":"1","to":"2"}]}}
        else:observed["plans"]={}
        return old_runner(argv,timeout)
    agent.runner=execute
    job=agent.dispatch(req);assert wait_job(agent,"succeeded")["id"]==job["id"]
    result=agent.policy_status("admin")
    assert result["job"]["percent"]==100 and "pin" not in result["plans"]["routine"]
    assert agent.policy_status("other")["job"] is None
    with pytest.raises(h.Rejected):agent.dispatch(req)
    req={"op":"policy_update_execute","actor":"admin","kind":"routine","action":"apply","confirmation":"UPDATE",
         "out_of_band":True,"nonce":agent.dispatch({**challenge,"action":"apply"})["nonce"]}
    observed["plans"]["routine"]["pin"]="c"*64
    with pytest.raises(h.Rejected):agent.dispatch(req)
    observed["plans"]["routine"]["pin"]="b"*64
    req["nonce"]=agent.dispatch({**challenge,"action":"apply"})["nonce"]
    job=agent.dispatch(req);assert wait_job(agent,"succeeded")["id"]==job["id"]
    assert agent.policy_status("admin")["job"]["percent"]==100
    observed.update(recovery_required=True)
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"challenge","actor":"admin","action":"restart","target":"frontend"})


def test_policy_update_api_requires_scope_auth_and_typed_apply(ops_env,monkeypatch):
    app=FastAPI();app.include_router(appliance.router)
    calls=[]
    def relay(data):calls.append(data);return {"nonce":"a"*64}
    monkeypatch.setattr(appliance,"relay",relay)
    path="/api/appliance/updates/policy/"
    status,_=asyncio.run(call(app,"GET",path+"status",{**ops_env,"X-XCache-Relay":"b"*64}))
    assert status==403 and not calls
    status,_=asyncio.run(call(app,"GET",path+"status",ops_env))
    assert status==200 and calls[-1]=={"op":"policy_update_status","actor":"admin"}
    body={"kind":"kernel","action":"apply"}
    status,_=asyncio.run(call(app,"POST",path+"challenge",{**ops_env,"Origin":"https://other.example"},body))
    assert status==403 and len(calls)==1
    status,_=asyncio.run(call(app,"POST",path+"challenge",ops_env,body))
    assert status==200 and calls[-1]=={"op":"policy_update_challenge","actor":"admin",**body}
    req={**body,"nonce":"a"*64,"confirmation":"UPDATE","out_of_band":True}
    for bad in ({**req,"package":"linux-image-test"},{**req,"kind":"arbitrary"},{**req,"action":"reboot"}):
        status,_=asyncio.run(call(app,"POST",path+"execute",ops_env,bad))
        assert status==422 and len(calls)==2
    status,_=asyncio.run(call(app,"POST",path+"execute",ops_env,{**req,"out_of_band":False}))
    assert status==400 and len(calls)==2
    status,_=asyncio.run(call(app,"POST",path+"execute",ops_env,req))
    assert status==202 and calls[-1]=={"op":"policy_update_execute","actor":"admin",**req}

def test_product_helper_hash_and_actor_bound_approved_release(agent,runner,monkeypatch):
    from pathlib import Path
    root=Path(__file__).resolve().parents[1]
    assert h.digest((root/"appliance"/"product-update.py").read_bytes())==h.PRODUCT_UPDATE_SHA
    assert h.digest((root/"common"/"release_protocol.py").read_bytes())==h.PRODUCT_PROTOCOL_SHA
    candidate="a"*64;token="b"*64
    approval={"supported":True,"plan_sha":token,"candidate_sha":candidate,"job":None}
    monkeypatch.setattr(h,"product_worker_status",lambda runner:approval)
    with pytest.raises(h.Rejected):
        agent.product_update_challenge("admin",candidate)
    agent.product_update_supported=True
    monkeypatch.setattr(agent,"power_profile_ready",lambda:True)
    with pytest.raises(h.Rejected):
        agent.product_update_challenge("admin","c"*64)
    nonce=agent.product_update_challenge("admin",candidate)["nonce"]
    for actor,sha in (("other",candidate),("admin","c"*64)):
        with pytest.raises(h.Rejected):
            agent.product_update_submit(actor,sha,nonce,"UPDATE",True)
    def mock_worker(job,plan):
        assert plan==token
        with agent.lock:
            job["state"]="succeeded"
            approval["job"]={"id":job["id"],"phase":"completed"}
    monkeypatch.setattr(agent,"worker",mock_worker)
    job=agent.product_update_submit("admin",candidate,nonce,"UPDATE",True)
    wait_job(agent,"succeeded")
    assert agent.product_update_status("admin",candidate)["job"]["phase"]=="completed"
    assert agent.product_update_status("other",candidate)["job"] is None
    with pytest.raises(h.Rejected):
        agent.product_update_submit("admin",candidate,nonce,"UPDATE",True)


def test_product_install_routes_fixed_cached_candidate(ops_env,monkeypatch):
    app=FastAPI();app.include_router(appliance.router)
    calls=[];bundle={"raw":b"manifest","signature":b"s"*64,"sha256":h.digest(b"manifest")}
    expected={"candidate":bundle["sha256"],"manifest":base64.b64encode(bundle["raw"]).decode(),"signature":base64.b64encode(bundle["signature"]).decode()}
    monkeypatch.setattr(appliance.release_cache,"approved_bundle",lambda:bundle)
    monkeypatch.setattr(appliance,"relay",lambda data:calls.append(data) or {"supported":False,"job":None})
    path="/api/appliance/product-release/install/"
    status,_=asyncio.run(call(app,"POST",path+"challenge",{**ops_env,"Origin":"https://other.example"},{}))
    assert status==403 and not calls
    status,_=asyncio.run(call(app,"POST",path+"challenge",ops_env,{"candidate":"b"*64}))
    assert status==422 and not calls
    status,_=asyncio.run(call(app,"GET",path+"status",ops_env))
    assert status==200 and calls[-1]=={"op":"product_update_status","actor":"admin",**expected}
    status,_=asyncio.run(call(app,"POST",path+"challenge",ops_env,{}))
    assert status==200 and calls[-1]=={"op":"product_update_challenge","actor":"admin",**expected}
    body={"nonce":"c"*64,"confirmation":"UPDATE","out_of_band":True}
    status,_=asyncio.run(call(app,"POST",path+"execute",ops_env,body))
    assert status==202 and calls[-1]=={"op":"product_update_execute","actor":"admin","candidate":expected["candidate"],**body}
    bundle=None
    status,_=asyncio.run(call(app,"POST",path+"challenge",ops_env,{}))
    assert status==409 and len(calls)==3

def test_stable_channel_bundle_bound_to_digest_and_never_caller_commands(agent,monkeypatch):
    raw=b"canonical bytes";sig=b"s"*64;candidate=h.digest(raw)
    manifest=base64.b64encode(raw).decode();signature=base64.b64encode(sig).decode()
    assert agent.product_bundle(candidate,manifest,signature)==(manifest,signature)
    for wrong in ("0"*64,None):
        with pytest.raises(h.Rejected):agent.product_bundle(wrong,manifest,signature)
    agent.product_update_supported=True
    monkeypatch.setattr(agent,"power_profile_ready",lambda:True)
    calls=[]
    def status(runner,bundle=None,prepare=False):
        calls.append((bundle,prepare))
        if bundle:
            return {"supported":True,"plan_sha":"b"*64 if prepare else None,"candidate_sha":candidate,"job":None}
        return {"supported":False,"plan_sha":None,"candidate_sha":None,"job":None}
    monkeypatch.setattr(h,"product_worker_status",status)
    assert agent.product_update_status("admin",candidate,manifest,signature)["supported"]
    assert calls[-1]==((manifest,signature),False)
    challenge=agent.product_update_challenge("admin",candidate,manifest,signature)
    assert challenge["nonce"] and calls[-1]==((manifest,signature),True)

def test_integrated_maintenance_lock_and_durable_web_recovery(agent):
    fd=h.maintenance_lock(agent.state,create=True)
    try:
        assert h.maintenance_lock_busy(agent.state)
        with pytest.raises(h.Rejected) as exc:
            agent.dispatch({"op":"challenge","actor":"admin","action":"restart","target":"collector"})
        assert exc.value.status==409
        # The web agent remains available for read-only observation.
        assert agent.dispatch({"op":"status","actor":"admin"}) is not None
    finally:
        os.close(fd)
    assert not h.maintenance_lock_busy(agent.state)
    marker=agent.state/"product-update-state.json"
    marker.write_text("{}")
    with pytest.raises(h.Rejected) as exc:
        agent.dispatch({"op":"challenge","actor":"admin","action":"restart","target":"collector"})
    assert exc.value.status==409
    marker.unlink()
    assert agent.dispatch({"op":"challenge","actor":"admin","action":"restart","target":"collector"})["nonce"]


def test_apt3_read_only_upgrade_preview_preserves_exact_dependency_annotations():
    lines = [
        "Inst netdata-plugin-systemd-units [2.13.1] (2.13.2 Netdata:repository.netdata.cloud [amd64]) []",
        "Inst netdata [2.13.1] (2.13.2 Netdata:repository.netdata.cloud [amd64]) [netdata-dashboard:amd64 ]",
        "Inst gpg [2.4.7] (2.4.8 Ubuntu:26.04/resolute-updates [amd64]) [gnupg:amd64 gpgsm:amd64 ]",
        "Inst libapt-pkg7.0 [3.2.1] (3.2.2ubuntu0.1 Ubuntu:26.04/resolute-updates [amd64])",
        "Inst linux-image-generic [1] (2 Ubuntu:26.04 [amd64]) [gpgsm:amd64 ]",
        "Conf libapt-pkg7.0 (3.2.2ubuntu0.1 Ubuntu:26.04/resolute-updates [amd64])",
    ]
    preview = h.update_upgrade_preview(lambda *a, **kw: SimpleNamespace(
        returncode=0, stdout="\n".join(lines)))
    assert preview["state"] == "simulated"
    assert preview["count"] == 4 and preview["kernel_count"] == 1
    assert preview["dependency_annotation_count"] == 3
    assert not preview["apply_supported"]
    assert preview["items"][0]["package"] == "netdata-plugin-systemd-units"
    assert preview["items"][0]["candidate"] == "2.13.2"
    assert preview["items"][2]["candidate"] == "2.4.8"
    for suffix in (" [] extra", " [gnupg:amd64]", " [gnupg:amd64  ]",
                   " [gnupg ]", " [gnupg:amd64 ; ]", " [] []", " [\t]"):
        bad = lines[0].removesuffix(" []") + suffix
        assert h.update_upgrade_preview(lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout=bad))["state"] == "unavailable"
    for removal in ("Remv essential [1]", "Purg essential [1]"):
        assert h.update_upgrade_preview(lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout="\n".join(lines + [removal])))["state"] == "unavailable"


def test_apt3_executable_workers_accept_empty_annotation_only_and_reject_removals():
    import importlib.util
    from pathlib import Path
    root = Path(h.__file__).parent
    def load_worker(name):
        spec = importlib.util.spec_from_file_location(name, root / (name + ".py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    legacy = load_worker("os-upgrade")
    policy = load_worker("os-policy-update")
    inst = "Inst curl [1] (2 Ubuntu:26.04/resolute-updates [amd64])"
    conf = "Conf curl (2 Ubuntu:26.04/resolute-updates [amd64])"
    reviewed = {"packages": [{"name": "curl", "from": "1", "to": "2"}]}
    for suffix in ("", " []"):
        out = inst + suffix + "\n" + conf + "\n"
        assert policy.parse_plan(out) == [
            {"name": "curl", "arch": "amd64", "from": "1", "to": "2"}]
        legacy.verify_simulation(out, reviewed)
    for out in (inst + " [gnupg:amd64 ]\n" + conf,
                inst + " [] extra\n" + conf,
                inst + "\n" + conf + " extra",
                inst + "\n" + conf + "\nRemv essential [1]",
                inst + "\n" + conf + "\nPurg essential [1]"):
        with pytest.raises(policy.Refuse):
            policy.parse_plan(out)
        with pytest.raises(legacy.Refuse):
            legacy.verify_simulation(out, reviewed)


def test_apt3_policy_resolves_only_unambiguous_later_configured_annotation_groups(monkeypatch):
    import importlib.util
    from pathlib import Path
    root = Path(h.__file__).parent
    spec = importlib.util.spec_from_file_location("os-policy-closure", root / "os-policy-update.py")
    w = importlib.util.module_from_spec(spec); spec.loader.exec_module(w)
    for name in ("bpftool","linux-libc-dev","linux-perf",
                 "linux-main-modules-zfs-7.0.0-56-generic",
                 "linux-main-modules-v4l2loopback-7.0.0-56-generic",
                 "linux-tools-common"):
        assert w.KERNEL.match(name) and h.KERNEL_PACKAGE.match(name)
    for name in ("bpftool-extra","linux-libc-dev-helper","linux-perf-helper","linux-base",
                 "linux-main-modules-other-7.0.0-56-generic","curl"):
        assert not w.KERNEL.match(name) and not h.KERNEL_PACKAGE.match(name)
    inst1 = "Inst dirmngr [2.4.8-4ubuntu3.1] (2.4.8-4ubuntu3.2 Ubuntu:26.04/resolute-updates [amd64]) [gnupg:amd64 ]"
    inst2 = "Inst gpgconf [2.4.8-4ubuntu3.1] (2.4.8-4ubuntu3.2 Ubuntu:26.04/resolute-updates [amd64]) [gnupg:amd64 gpgsm:amd64 ]"
    inst3 = "Inst gnupg [2.4.8-4ubuntu3.1] (2.4.8-4ubuntu3.2 Ubuntu:26.04/resolute-updates [all]) [gpgsm:amd64 ]"
    inst4 = "Inst gpgsm [2.4.8-4ubuntu3.1] (2.4.8-4ubuntu3.2 Ubuntu:26.04/resolute-updates [amd64]) []"
    confs = ["Conf "+name+" (2.4.8-4ubuntu3.2 Ubuntu:26.04/resolute-updates ["+arch+"])"
             for name,arch in [("dirmngr","amd64"),("gpgconf","amd64"),("gnupg","all"),("gpgsm","amd64")]]
    lines = [inst1,inst2,inst3,inst4,*confs]
    edges = []
    plan = w.parse_plan("\n".join(lines),native_arch="amd64",annotation_edges=edges)
    assert len(plan)==4 and (("dirmngr","amd64"),("gnupg","all")) in edges
    assert (("gpgconf","amd64"),("gpgsm","amd64")) in edges
    assert (("gnupg","all"),("gpgsm","amd64")) in edges
    attempts = [
        [inst1.replace("gnupg:amd64", "unknown:amd64"),*lines[1:]],
        [inst1.replace("gnupg:amd64", "gnupg:arm64"),*lines[1:]],
        [inst1.replace("gnupg:amd64 ", "gnupg:amd64 gnupg:amd64 "),*lines[1:]],
        [inst1.replace("gnupg:amd64 ", "gnupg:amd64 ; "),*lines[1:]],
        [inst1.replace("gnupg:amd64 ", "gnupg:amd64"),*lines[1:]],
        [inst3,confs[2],inst1,inst2,inst4,confs[0],confs[1],confs[3]],
        [*lines[:-1],confs[-1].replace("3.2","3.3")],
        [*lines[:-1]],
        [*lines,"Remv essential [1]"],
        [*lines,"Purg essential [1]"],
        [*lines,"Inst gnupg:amd64 [1] (2 Ubuntu [amd64])","Conf gnupg:amd64 (2 Ubuntu [amd64])"],
    ]
    for bad in attempts:
        with pytest.raises(w.Refuse):
            w.parse_plan("\n".join(bad),native_arch="amd64")
    # Cross-scope transient groups are deferred as a unit; unrelated reviewed
    # roots still enter the exact second simulation. Solver cannot reintroduce
    # the deferred group via a hidden dependency.
    grouped = "\n".join([
        "Inst tool-a [1] (2 Ubuntu [amd64]) [linux-image-test:amd64 ]",
        "Inst linux-image-test [1] (2 Ubuntu [amd64])",
        "Inst tool-b [1] (2 Ubuntu [amd64]) [tool-a:amd64 ]",
        "Inst standalone [1] (2 Ubuntu [amd64])",
        "Conf tool-a (2 Ubuntu [amd64])",
        "Conf linux-image-test (2 Ubuntu [amd64])",
        "Conf tool-b (2 Ubuntu [amd64])",
        "Conf standalone (2 Ubuntu [amd64])"])
    isolated = "Inst standalone [1] (2 Ubuntu [amd64])\nConf standalone (2 Ubuntu [amd64])"
    def solver(args,cfg):
        if "upgrade" in args:return grouped
        assert args[-1:]==("standalone:amd64=2",)
        return isolated
    monkeypatch.setattr(w,"apt",solver)
    selected,deferred=w.plan_scope("routine","fixture",native_arch="amd64")
    assert [row["name"] for row in selected]==["standalone"] and deferred==3
    monkeypatch.setattr(w,"apt",lambda args,cfg:grouped)
    selected,deferred=w.plan_scope("routine","fixture",native_arch="amd64")
    assert selected==[] and deferred==4

    # Cross-scope dependency introduced only by exact solve, not present in
    # discovery's annotation graph: independently re-solve unrelated roots.
    routine_broad = "\n".join([
        "Inst tool-a [1] (2 Ubuntu [amd64])",
        "Inst tool-b [1] (2 Ubuntu [amd64])",
        "Inst standalone [1] (2 Ubuntu [amd64])",
        "Conf tool-a (2 Ubuntu [amd64])","Conf tool-b (2 Ubuntu [amd64])",
        "Conf standalone (2 Ubuntu [amd64])"])
    calls=[]
    def exact_solver(args,cfg):
        if "upgrade" in args:return routine_broad
        calls.append(args)
        roots=[arg.split(":")[0] for arg in args[4:]]
        installs=["Inst "+name+" [1] (2 Ubuntu [amd64])" for name in roots]
        configs=["Conf "+name+" (2 Ubuntu [amd64])" for name in roots]
        if "tool-b" in roots:
            installs.append("Inst linux-image-test [1] (2 Ubuntu [amd64])")
            configs.append("Conf linux-image-test (2 Ubuntu [amd64])")
        return "\n".join(installs+configs)
    monkeypatch.setattr(w,"apt",exact_solver)
    selected,deferred=w.plan_scope("routine","fixture",native_arch="amd64")
    assert [row["name"] for row in selected]==["tool-a","standalone"] and deferred==1
    assert calls[-1][-2:]==("tool-a:amd64=2","standalone:amd64=2")
    # Malformed output / changed roots are not treated as a scope conflict.
    monkeypatch.setattr(w,"apt",lambda args,cfg:routine_broad if "upgrade" in args else "Inst bad")
    with pytest.raises(w.Refuse):
        w.plan_scope("routine","fixture",native_arch="amd64")


def test_ubuntu26_kernel_adjacent_packages_are_reviewed_separately(monkeypatch):
    import importlib.util
    from pathlib import Path
    root = Path(h.__file__).parent
    spec = importlib.util.spec_from_file_location("os-policy-ubuntu26", root / "os-policy-update.py")
    w = importlib.util.module_from_spec(spec); spec.loader.exec_module(w)
    kernel_names = [
        "bpftool","linux-libc-dev","linux-perf","linux-tools-common",
        "linux-main-modules-zfs-7.0.0-56-generic",
        "linux-main-modules-v4l2loopback-7.0.0-56-generic","linux-image-generic"]
    routine_names = ["curl","gnupg"]
    def simulation(names):
        return "\n".join(["Inst "+name+" [1] (2 Ubuntu [amd64])" for name in names] +
                         ["Conf "+name+" (2 Ubuntu [amd64])" for name in names])
    def solver(args,cfg):
        if "upgrade" in args:return simulation(kernel_names+routine_names)
        roots=[arg.split(":")[0] for arg in args[4:]]
        assert roots==kernel_names or roots==routine_names
        return simulation(roots)
    monkeypatch.setattr(w,"apt",solver)
    routine,rd=w.plan_scope("routine","fixture",native_arch="amd64")
    kernel,kd=w.plan_scope("kernel","fixture",native_arch="amd64")
    assert [row["name"] for row in routine]==routine_names and rd==len(kernel_names)
    assert [row["name"] for row in kernel]==kernel_names and kd==len(routine_names)
