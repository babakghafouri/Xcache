import asyncio
import importlib.util
import os
from pathlib import Path

import pytest
from fastapi import HTTPException
from backend import appliance
from backend.ops_origins import exact_origin, management_origins, policy_for_headers, dashboard_write_policy
from test_appliance_ops import request, ops_env


def test_exact_loopback_https_and_explicit_private_http_only():
    old="http://127.0.0.1:18088"
    extra="https://192.168.50.10:8443,https://management.example,http://192.168.50.10:8088"
    allowed=management_origins(old,extra)
    assert [a.secure for a in allowed]==[True,True,True,False]
    assert exact_origin("http://[::1]:8088").secure
    assert exact_origin("http://[fd00::1]:8088").secure is False


@pytest.mark.parametrize("value",["https://*.example","https://example/path","https://example/",
    "https://example:443","https://user@example","https://example?x=1","https://example#x",
    "https://EXAMPLE","https://example,evil","https://example\n","http://example",
    "http://8.8.8.8","http://100.64.0.1","http://0.0.0.0","http://169.254.1.1",
    "http://[fc00::1%eth0]:8088","https://example:0"])
def test_origin_rejects_noncanonical_and_untrusted(value):
    with pytest.raises(ValueError): exact_origin(value)


def test_primary_secure_and_unique_authority():
    with pytest.raises(ValueError):management_origins("http://192.168.1.2:8088")
    with pytest.raises(ValueError):management_origins("https://192.168.1.2","http://192.168.1.2")
    with pytest.raises(ValueError):management_origins("https://example","https://other,https://other")


def browser(origin,host,**kwargs):
    return {"Origin":origin,"Host":host,"Sec-Fetch-Site":"same-origin",
            "X-XCache-Operation":"1","Content-Type":"application/json",**kwargs}


def test_exact_host_origin_and_secure_write_readonly():
    allowed=management_origins("http://127.0.0.1:18088",
        "https://192.168.50.10:8443,https://management.example,http://192.168.50.10:8088")
    secure=browser("https://192.168.50.10:8443","192.168.50.10:8443")
    assert policy_for_headers(secure,allowed,mutate=True).secure
    assert policy_for_headers(browser("http://127.0.0.1:18088","127.0.0.1:18088"),allowed,mutate=True).secure
    private=browser("http://192.168.50.10:8088","192.168.50.10:8088",
                    **{"X-Forwarded-Proto":"https","X-Forwarded-Host":"management.example"})
    assert not policy_for_headers(private,allowed).secure
    for args in ({"mutate":True},{"sensitive":True}):
        with pytest.raises(ValueError):policy_for_headers(private,allowed,**args)
    for wrong in (browser("https://management.example","192.168.50.10:8443"),
                  browser("https://evil.example","evil.example"),
                  {**secure,"Origin":"http://192.168.50.10:8443"},
                  {**secure,"Sec-Fetch-Site":"cross-site"},
                  {**secure,"X-XCache-Operation":""},
                  {**secure,"Origin":""}):
        with pytest.raises(ValueError):policy_for_headers(wrong,allowed,mutate=True)


def test_alert_write_default_secure_and_configured_origin_only():
    local=browser("http://127.0.0.1:8088","127.0.0.1:8088")
    assert dashboard_write_policy(local).secure
    with pytest.raises(ValueError):dashboard_write_policy(browser("http://192.168.1.3:8088","192.168.1.3:8088"))
    with pytest.raises(ValueError):dashboard_write_policy(local,"https://other")
    assert dashboard_write_policy(browser("https://192.168.50.10:8443","192.168.50.10:8443"),
        "http://127.0.0.1:18088","https://192.168.50.10:8443").secure


def test_actual_ops_status_readonly_blocks_relay_mutations_and_download(monkeypatch,ops_env):
    monkeypatch.setenv("XCACHE_OPS_ORIGINS","https://192.168.50.10:8443,http://192.168.50.10:8088")
    private={**ops_env,"Host":"192.168.50.10:8088","Origin":"http://192.168.50.10:8088"}
    calls=[]
    def mock_relay(data):
        calls.append(data["op"]);return {"available":True}
    monkeypatch.setattr(appliance,"relay",mock_relay)
    result=appliance.status(request(private))
    assert result["available"] and not result["write_allowed"] and result["access_mode"]=="read_only"
    with pytest.raises(HTTPException):appliance.challenge(request(private),appliance.Action(action="backup",target="configuration"))
    with pytest.raises(HTTPException):appliance.download(request(private),"a"*32)
    assert calls==["status"]
    tls={**ops_env,"Host":"192.168.50.10:8443","Origin":"https://192.168.50.10:8443"}
    assert appliance.status(request(tls))["write_allowed"]
    appliance.challenge(request(tls),appliance.Action(action="backup",target="configuration"))
    assert calls[-1]=="challenge"


def test_invalid_config_fails_closed(monkeypatch,ops_env):
    monkeypatch.setenv("XCACHE_OPS_ORIGINS","https://*.example")
    monkeypatch.setattr(appliance,"relay",lambda *_:pytest.fail("Invalid configuration relayed"))
    with pytest.raises(HTTPException) as e:
        appliance.status(request(ops_env))
    assert e.value.status_code==503


def config_module():
    path=Path(__file__).resolve().parents[1]/"appliance/configure-relay.py"
    spec=importlib.util.spec_from_file_location("configure_relay",path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def test_origin_update_keeps_existing_relay_and_other_secrets_unmodified():
    m=config_module()
    starting="DASHBOARD_USER=admin\nDASHBOARD_PASSWORD=do-not-log-this\nCLICKHOUSE_PASSWORD=also-secret\n"
    configured=m.configure_text(starting,["http://127.0.0.1:18088"])
    token=m.literal(configured,"XCACHE_OPS_RELAY")
    updated=m.configure_text(configured,["--add-origins","https://192.168.50.10:8443"])
    assert updated.startswith(configured) and token==m.literal(updated,"XCACHE_OPS_RELAY")
    assert m.literal(updated,"XCACHE_OPS_ORIGIN")=="http://127.0.0.1:18088"
    assert m.literal(updated,"XCACHE_OPS_ORIGINS")=="https://192.168.50.10:8443"
    assert m.configure_text(updated,["--add-origins","https://192.168.50.10:8443"])==updated
    changed=m.configure_text(updated,["--set-additional-origins","https://management.example"])
    assert m.literal(changed,"DASHBOARD_PASSWORD")=="do-not-log-this"
    assert m.literal(changed,"XCACHE_OPS_ORIGINS")=="https://management.example"
    assert m.literal(m.configure_text(changed,["--set-additional-origins"]),"XCACHE_OPS_ORIGINS")==""
    with pytest.raises(ValueError):m.configure_text(updated,["--add-origins","http://8.8.8.8"])
