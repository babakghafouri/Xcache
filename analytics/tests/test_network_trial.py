"""Network trial relay contract, actor-bound one-use preview, and exact origin."""
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from backend import appliance
from appliance import host_agent as h

TARGET="https://192.0.2.20:8443"
OLD="https://192.0.2.10:8443"
FINGERPRINT="a"*64
TOKEN="b"*64
SETTINGS={"mode":"static","address":"192.0.2.20/24","gateway":"192.0.2.1","dns":["192.0.2.53"]}

def test_agent_network_trial_nonce_and_actor_binding(tmp_path,monkeypatch):
    calls=[]
    def runner(kind,payload,timeout=16):
        calls.append(payload)
        if payload["op"]=="preview":
            return {"ok":True,"data":{"interface":"ens34","current":SETTINGS,"configured":SETTINGS,
                 "desired":SETTINGS,"supported_apply":False,"apply_reason":"Fixture",
                 "ipv6_preserved":True,"web_apply":True,"web_origin":TARGET,"fingerprint":FINGERPRINT}}
        if payload["op"]=="web_begin":
            assert payload["fingerprint"]==FINGERPRINT
            assert payload["fields"]==SETTINGS
            return {"ok":True,"data":{"state":"queued","origin":TARGET,"expires_in":180}}
        return {"ok":True,"data":{"state":"none"}}
    monkeypatch.setattr(h,"NETWORK_ROLLBACK_MARKER",str(tmp_path/"netplan-marker.json"))
    a=h.Agent(tmp_path/"state",admin_runner=runner,admin_ready=lambda _:True,boot=lambda:"fixture")
    p=a.dispatch({"op":"network_preview","actor":"admin","fields":SETTINGS})
    assert p["web_apply"] and p["web_origin"]==TARGET and "fingerprint" not in p
    request={"op":"network_execute","actor":"admin","nonce":p["nonce"],"confirmation":"APPLY"}
    with pytest.raises(h.Rejected):
        a.dispatch({**request,"actor":"other"})
    assert a.dispatch(request)["state"]=="queued"
    with pytest.raises(h.Rejected):
        a.dispatch(request)
    marker=tmp_path/"netplan-marker.json"
    marker.write_text("pending")
    with pytest.raises(h.Rejected):
        a.dispatch({"op":"challenge","actor":"admin","action":"reboot","target":"host"})
    assert a.dispatch({"op":"network_trial","actor":"admin","origin":TARGET})=={"state":"none"}
    assert calls[-1]=={"op":"web_status","actor":"admin","origin":TARGET}

def test_backend_trial_uses_authenticated_policy_not_body_origin(monkeypatch):
    calls=[]
    def relay(payload):
        calls.append(payload)
        return {"state":"confirmed"}
    monkeypatch.setattr(appliance,"authorize",lambda request,**kw:("admin",SimpleNamespace(value=TARGET)))
    monkeypatch.setattr(appliance,"relay",relay)
    assert appliance.network_trial(None,appliance.EmptyAdminRequest())=={"state":"confirmed"}
    assert calls[-1]["origin"]==TARGET
    assert appliance.network_confirm(None,appliance.NetworkConfirmation(token=TOKEN,confirmation="KEEP"))=={"state":"confirmed"}
    assert calls[-1]=={"op":"network_confirm","actor":"admin","origin":TARGET,"token":TOKEN,"confirmation":"KEEP"}

def test_backend_refuses_unlisted_direct_origin_preview(monkeypatch):
    monkeypatch.setenv("XCACHE_OPS_ORIGIN",OLD)
    monkeypatch.delenv("XCACHE_OPS_ORIGINS",raising=False)
    monkeypatch.setattr(appliance,"actor",lambda request,**kw:"admin")
    monkeypatch.setattr(appliance,"relay",lambda payload:{"web_apply":True,"web_origin":TARGET,"nonce":TOKEN})
    result=appliance.network_preview(None,appliance.NetworkPreview(**SETTINGS))
    assert not result["web_apply"] and "nonce" not in result
    monkeypatch.setenv("XCACHE_OPS_ORIGINS",TARGET)
    assert appliance.network_preview(None,appliance.NetworkPreview(**SETTINGS))["web_apply"]

def test_trial_response_rejects_non_ipv4_https_origin():
    with pytest.raises(ValueError):
        h.network_trial_data({"ok":True,"data":{"state":"queued","origin":"https://evil.example","expires_in":180}})

def test_dhcp_dns_payload():
    assert h.network_preview_request({"mode":"dhcp","dns":["192.0.2.53"]})=={"op":"preview","mode":"dhcp","dns":["192.0.2.53"]}


def test_only_exact_web_transitions_use_constrained_root_service():
    for op in ("status","preview","web_status","unrecognized"):
        assert h.admin_helper_argv("network",{"op":op})==("/usr/local/sbin/xcache-network","--stdin")
    a=h.admin_helper_argv("network",{"op":"web_begin","fields":{"bad":"; reboot"}})
    b=h.admin_helper_argv("network",{"op":"web_confirm","token":"test"})
    assert a==b
    assert a[0]=="/usr/bin/systemd-run" and a[-3:]==("--","/usr/local/sbin/xcache-network","--stdin")
    assert "--property=ProtectSystem=strict" in a
    assert "--property=ReadWritePaths=/etc/netplan" in a
    assert all("reboot" not in v and "CAP_NET_ADMIN" not in v for v in a)
    assert h.admin_helper_argv("storage",{"op":"web_begin"})==("/usr/local/sbin/xcache-storage","--stdin")
