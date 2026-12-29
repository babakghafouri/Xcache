import asyncio
import json
import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI,HTTPException
from appliance import host_agent as h
from backend import appliance
from test_appliance_ops import Runner, ops_env, call, wait_job

UUID="12345678-1234-1234-1234-123456789abc"
TOKEN="a"*64
CONFIRM="GROW "+UUID
BEFORE=100*1024**3
AFTER=200*1024**3
STATUS={"schema":1,"ok":True,"status":{
    "volume":{"device":"/dev/sdb","filesystem_bytes":BEFORE,"device_bytes":AFTER,"used_bytes":BEFORE//2,
              "available_bytes":BEFORE//2,"can_grow":True},
    "disks":[{"device":"/dev/sda","size_bytes":BEFORE,"role":"system","label":"System protected"},
             {"device":"/dev/sdb","size_bytes":AFTER,"role":"cache","label":"Cache"}],
    "candidates":[{"device":"/dev/sdc","identity":"private-stable-id","size_bytes":AFTER,"used_bytes":0,"reserve_bytes":BEFORE}],
    "candidate_error":None,
    "operations":{k:{"supported":k=="grow","available":k=="grow","reason":"Verified growth" if k=="grow" else "Not supported"}
                  for k in ("grow","add","remove","shrink")}}}
PREVIEW={"schema":1,"ok":True,"preview":{"action":"grow","token":TOKEN,"confirmation":CONFIRM,
    "device":"/dev/sdb","filesystem_bytes":BEFORE,"device_bytes":AFTER,"added_bytes":AFTER-BEFORE,
    "warning":"Brief service restart; XFS growth irreversible.","expires_in":300}}
RESULT={"schema":1,"ok":True,"result":{"action":"grow","filesystem_bytes":AFTER-100000,"device_bytes":AFTER,"verified":True}}
CURRENT={"mode":"dhcp","address":"192.0.2.10/24","gateway":"192.0.2.1","dns":["192.0.2.53"]}
NETWORK={"ok":True,"message":"Network status loaded.","data":{
    "interface":"ens192","current":CURRENT,"configured":CURRENT,"desired":None,
    "supported_apply":False,"apply_reason":"Local console only.","ipv6_preserved":True}}


@pytest.fixture
def admin_agent(tmp_path):
    captured=[]
    def runner(kind,payload,timeout=16):
        captured.append((kind,payload,timeout))
        if kind=="storage":
            return {"status":STATUS,"preview":PREVIEW,"apply":RESULT}[payload["op"]]
        if payload["op"]=="preview":
            return {**NETWORK,"data":{**NETWORK["data"],"desired":{
                "mode":payload["mode"],"address":payload.get("address"),
                "gateway":payload.get("gateway"),"dns":payload.get("dns",[])}}}
        return NETWORK
    a=h.Agent(tmp_path,runner=Runner(),boot=lambda:"boot",delay=lambda _:None,
              admin_runner=runner,admin_ready=lambda kind:True)
    return a,captured


def test_storage_status_sanitized_and_unsupported_actions_forced_false(admin_agent):
    a,calls=admin_agent
    result=a.dispatch({"op":"storage_status","actor":"admin"})
    assert result["volume"]["device"]=="/dev/sdb"
    assert result["disks"][0]["role"]=="system" and result["operations"]["grow"]["available"]
    assert "identity" not in result["candidates"][0]
    assert all(not result["operations"][key]["available"] for key in ("add","remove","shrink"))
    assert calls==[("storage",{"op":"status"},16)]


def test_storage_actor_nonce_confirmation_helper_token_and_verified_job(admin_agent):
    a,calls=admin_agent
    plan=a.dispatch({"op":"storage_preview","actor":"admin"})
    assert plan["expires_in"]==120 and "token" not in plan and plan["confirmation"]==CONFIRM
    for actor,confirmation in (("other",CONFIRM),("admin","GROW ffffffff-ffff-ffff-ffff-ffffffffffff")):
        with pytest.raises(h.Rejected):
            a.dispatch({"op":"storage_execute","actor":actor,"nonce":plan["nonce"],"confirmation":confirmation})
    with pytest.raises(h.Rejected):
        a.dispatch({"op":"storage_execute","actor":"admin","nonce":plan["nonce"],"confirmation":CONFIRM,"device":"/dev/sda"})
    accepted=a.dispatch({"op":"storage_execute","actor":"admin","nonce":plan["nonce"],"confirmation":CONFIRM})
    result=wait_job(a,"succeeded")
    assert result["id"]==accepted["id"] and result["result"]["verified"]
    assert calls[-1]==("storage",{"op":"apply","action":"grow","token":TOKEN,"confirmation":CONFIRM},520)
    assert TOKEN not in (a.state/"jobs.json").read_text()
    with pytest.raises(h.Rejected):
        a.dispatch({"op":"storage_execute","actor":"admin","nonce":plan["nonce"],"confirmation":CONFIRM})


def test_growth_superseded_expired_and_failure_do_not_repeat(admin_agent):
    a,calls=admin_agent
    now=[100.];a.now=lambda:now[0]
    first=a.storage_preview("admin");second=a.storage_preview("admin")
    with pytest.raises(h.Rejected):a.storage_submit("admin",first["nonce"],CONFIRM)
    now[0]+=121
    with pytest.raises(h.Rejected):a.storage_submit("admin",second["nonce"],CONFIRM)
    fresh=a.storage_preview("admin")
    a.admin_runner=lambda *args,**kwargs:{"schema":1,"ok":True,"result":{"action":"grow","verified":False,"filesystem_bytes":AFTER,"device_bytes":AFTER}}
    a.storage_submit("admin",fresh["nonce"],CONFIRM)
    result=wait_job(a,"failed")
    assert "result" not in result
    assert not any(row[1]["op"]=="apply" for row in calls)
    with pytest.raises(h.Rejected):a.storage_submit("admin",fresh["nonce"],CONFIRM)


def test_network_status_preview_only_and_validation(admin_agent):
    a,calls=admin_agent
    data=a.dispatch({"op":"network_status","actor":"admin"})
    assert data["interface"]=="ens192" and data["web_apply"] is False
    desired={"mode":"static","address":"192.0.2.10/24","gateway":"192.0.2.1","dns":["192.0.2.53"]}
    preview=a.dispatch({"op":"network_preview","actor":"admin","fields":desired})
    assert preview["desired"]==desired and preview["web_apply"] is False
    assert calls[-1]==("network",{"op":"preview",**desired},16)
    assert a.dispatch({"op":"network_preview","actor":"admin","fields":{"mode":"dhcp"}})["desired"]["mode"]=="dhcp"
    count=len(calls)
    for invalid in ({**desired,"gateway":"198.51.100.1"},{**desired,"interface":"ens192"},{"mode":"dhcp","dns":["not-an-ip"]}):
        with pytest.raises(h.Rejected):a.dispatch({"op":"network_preview","actor":"admin","fields":invalid})
    with pytest.raises(h.Rejected):a.dispatch({"op":"network_execute","actor":"admin","fields":desired})
    with pytest.raises(h.Rejected):a.dispatch({"op":"network_execute","actor":"admin","nonce":"a"*64,"confirmation":"APPLY"})
    assert len(calls)==count


def test_management_api_exact_fields_secure_origin_and_gated_network_execute(admin_agent,ops_env,monkeypatch):
    a,captured=admin_agent
    app=FastAPI();app.include_router(appliance.router)
    def dispatch(data):
        try:return a.dispatch(data)
        except h.Rejected as e:raise HTTPException(e.status,str(e))
    monkeypatch.setattr(appliance,"relay",dispatch)
    def req(method,path,body=None,headers=ops_env):
        return asyncio.run(call(app,method,"/api/appliance/"+path,headers,body))
    assert req("GET","storage/status")[0]==200
    assert req("POST","storage/preview",{"device":"/dev/sda"})[0]==422
    assert req("POST","storage/preview",{},headers={**ops_env,"Origin":"https://evil.example"})[0]==403
    monkeypatch.setenv("XCACHE_OPS_ORIGINS","http://192.168.50.10:8088")
    private={**ops_env,"Host":"192.168.50.10:8088","Origin":"http://192.168.50.10:8088"}
    assert req("GET","network/status",headers=private)[0]==403
    code,body=req("POST","storage/preview",{})
    assert code==200
    p=json.loads(body)
    assert req("POST","storage/execute",{"nonce":p["nonce"],"confirmation":CONFIRM,"token":TOKEN})[0]==422
    assert req("POST","storage/execute",{"nonce":p["nonce"],"confirmation":CONFIRM})[0]==202
    wait_job(a,"succeeded")
    assert req("POST","network/preview",{"mode":"dhcp"})[0]==200
    assert req("POST","network/execute",{"mode":"dhcp"})[0]==422
    assert req("POST","network/execute",{"nonce":"a"*64,"confirmation":"APPLY"})[0]==409
    assert req("POST","network/execute",{"nonce":"a"*64,"confirmation":"APPLY"},headers=private)[0]==403


def test_real_bounded_subprocess_transport_no_arbitrary_command(tmp_path,monkeypatch):
    script=tmp_path/"fixture-helper"
    script.write_text("#!/usr/bin/python3\nimport sys,json\nassert sys.argv[1:]==['--stdin']\nobj=json.load(sys.stdin)\nassert obj=={'op':'status'}\nprint(json.dumps({'ok':True,'data':{'test':1}}))\n")
    script.chmod(0o700)
    monkeypatch.setitem(h.ADMIN_HELPERS,"storage",(str(script),b"fixture"))
    monkeypatch.setattr(h,"admin_helper_ready",lambda _:True)
    assert h.admin_helper("storage",{"op":"status"},timeout=3)=={"ok":True,"data":{"test":1}}
    script.write_text("#!/usr/bin/python3\nimport sys\nsys.stdin.read()\nprint('x'*70000)\n")
    with pytest.raises(h.Rejected):h.admin_helper("storage",{"op":"status"},timeout=3)


def test_actual_shared_storage_contract_adapter(monkeypatch):
    # Exercise the real protocol implementation using a verified-plan fixture,
    # never lsblk or restart commands against the test host.
    import importlib.util
    from importlib.machinery import SourceFileLoader
    from contextlib import nullcontext
    source=Path(__file__).resolve().parents[2]/"appliance/console/xcache-storage"
    loader=SourceFileLoader("shared_storage",str(source))
    spec=importlib.util.spec_from_loader(loader.name,loader)
    module=importlib.util.module_from_spec(spec);loader.exec_module(module)
    class Store:
        value=None
        def put(self,p):self.value=p
        def get(self):return self.value
        def consume(self):self.value=None
    store=Store()
    plan={"can_grow":True,"uuid":UUID,"device":"/dev/sdb","filesystem":BEFORE,
          "device_bytes":AFTER,"xfs_data_bytes":BEFORE+100000}
    status=module.json_dispatch({"op":"status"},euid=0,status=lambda:STATUS["status"])
    assert h.storage_status_data(status)["operations"]["grow"]["available"]
    preview=module.json_dispatch({"op":"preview","action":"grow"},euid=0,planner=lambda:plan,
                                  locker=nullcontext,store=store)
    decoded=h.storage_preview_data(preview)
    result=module.json_dispatch({"op":"apply","action":"grow","token":decoded["token"],"confirmation":CONFIRM},
         euid=0,planner=lambda:plan,locker=nullcontext,store=store,
         grow=lambda input_plan,answer,planner:{"filesystem":AFTER-100000,"device_bytes":AFTER})
    assert h.storage_result_data(result,decoded)["verified"] is True and store.value is None


def test_actual_shared_network_preview_adapter_uses_fixture_only():
    import importlib.util
    from importlib.machinery import SourceFileLoader
    source=Path(__file__).resolve().parents[2]/"appliance/console/tests/test_network.py"
    loader=SourceFileLoader("shared_network_tests",str(source))
    spec=importlib.util.spec_from_loader(loader.name,loader)
    module=importlib.util.module_from_spec(spec);loader.exec_module(module)
    fixture=module.NetworkTests("test_strict_preview_only_current_config_unchanged")
    fixture.setUp()
    try:
        initial=fixture.path.read_bytes()
        status=h.network_status_data({"ok":True,"data":fixture.manager.plan()["public"]})
        assert status["interface"]=="ens34" and status["web_apply"] is False
        request=h.network_preview_request({"mode":"static","address":"192.0.2.10/24",
                                           "gateway":"192.0.2.1","dns":["192.0.2.53"]})
        desired=module.net.desired_request(request)
        preview=h.network_status_data({"ok":True,"data":fixture.manager.plan(desired)["public"]})
        assert preview["desired"]["address"]=="192.0.2.10/24" and not preview["web_apply"]
        assert fixture.path.read_bytes()==initial
        assert not any("apply" in cmd or "try" in cmd for cmd in fixture.calls)
    finally:
        fixture.tearDown()


def test_managed_installer_boot_runtime_and_no_netplan_write_scope():
    root=Path(__file__).resolve().parents[2]
    unit=(root/"analytics/appliance/xcache-ops.service").read_text()
    installer=(root/"analytics/appliance/install-host-agent.sh").read_text()
    tmpfiles=(root/"appliance/console/xcache-storage-tmpfiles.conf").read_text()
    assert "systemd-tmpfiles-setup.service" in unit
    assert "/run/xcache-storage" in unit and "ReadWritePaths=" in unit
    assert "d /run/xcache-storage 0700 root root -" in tmpfiles
    assert 'systemd-tmpfiles --create "$tmpfiles"' in installer
    assert '0:0:700' in installer
    assert "RestrictAddressFamilies=AF_UNIX AF_NETLINK" in unit
    assert "CapabilityBoundingSet=~CAP_NET_ADMIN CAP_NET_RAW" in unit
    assert "/etc/netplan" not in unit
