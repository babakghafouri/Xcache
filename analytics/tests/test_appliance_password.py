import asyncio
import json
import logging
from pathlib import Path

import pytest
from fastapi import FastAPI,HTTPException
from appliance import host_agent as h
from backend import appliance
from test_appliance_ops import Runner, ops_env, call, wait_job

CURRENT = "ExampleCurrent16!"
NEW = "ExampleNewPassword16!"
OTHER = "MismatchPassword16!"


@pytest.fixture
def password_agent(tmp_path):
    captured=[]
    a=h.Agent(tmp_path,runner=Runner(),boot=lambda:"boot",delay=lambda _:None,
              password_runner=lambda current,new:captured.append((current,new)),
              password_ready=lambda:True,password_recovery=lambda:False)
    return a,captured


def challenge(a,actor="admin"):
    return a.dispatch({"op":"password_challenge","actor":actor})["nonce"]


def execute(a,nonce,actor="admin",current=CURRENT,new=NEW):
    return a.dispatch({"op":"password_execute","actor":actor,"nonce":nonce,"confirmation":"CHANGE",
                       "current_password":current,"new_password":new})


def test_password_async_no_secrets_in_job_or_logs(password_agent,caplog):
    a,captured=password_agent
    with caplog.at_level(logging.INFO):
        nonce=challenge(a)
        assert not any(CURRENT in str(v) or NEW in str(v) for v in a.pending.values())
        job=execute(a,nonce)
        result=wait_job(a,"succeeded")
    assert captured==[(CURRENT,NEW)] and job["id"]==result["id"]
    assert result["action"]=="password" and result["target"]=="dashboard"
    for value in (CURRENT,NEW):
        assert value not in (a.state/"jobs.json").read_text()
        assert value not in caplog.text
        assert value not in json.dumps(job)
    with pytest.raises(h.Rejected):execute(a,nonce)
    assert a.status("admin")["password_supported"]
    assert a.status("admin")["password_recovery_required"] is False


def test_bad_password_requests_and_nonce_bound_to_actor(password_agent):
    a,captured=password_agent
    nonce=challenge(a)
    for args in ({"actor":"viewer"},{"current":"short"},{"new":CURRENT},{"new":"new password with spaces"}):
        with pytest.raises(h.Rejected):execute(a,nonce,**args)
    with pytest.raises(h.Rejected):a.submit("admin","password","dashboard",nonce,"CHANGE")
    assert not captured
    execute(a,nonce);wait_job(a,"succeeded")
    assert len(captured)==1


def test_recovery_pending_and_helper_failure_rate_limit(password_agent):
    a,captured=password_agent
    a.password_recovery=lambda:True
    with pytest.raises(h.Rejected):challenge(a)
    a.password_recovery=lambda:False
    def fail(*args):
        raise RuntimeError("sanitized helper error")
    a.password_runner=fail
    for _ in range(3):
        execute(a,challenge(a));wait_job(a,"failed")
    with pytest.raises(h.Rejected) as e:
        execute(a,challenge(a))
    assert e.value.status==429


def test_password_helper_invocation_is_fixed_and_stdin_only(monkeypatch):
    calls=[]
    class Proc:
        returncode=0
        def __init__(self,argv,**kwargs):
            calls.append((argv,kwargs))
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def communicate(self,input,timeout):
            calls.append((input,timeout))
    monkeypatch.setattr(h,"password_helper_ready",lambda:True)
    monkeypatch.setattr(h,"password_recovery_pending",lambda:False)
    monkeypatch.setattr(h.subprocess,"Popen",Proc)
    h.password_command(CURRENT,NEW)
    argv,kwargs=calls[0]
    assert argv==(h.PASSWORD_HELPER,"--stdin")
    assert CURRENT not in str(argv) and NEW not in str(kwargs["env"])
    assert kwargs["stdout"]==h.subprocess.DEVNULL and kwargs["stderr"]==h.subprocess.DEVNULL
    assert json.loads(calls[1][0])=={"current_password":CURRENT,"new_password":NEW}
    assert calls[1][1]==300


def test_password_api_rejects_bad_body_without_echo_and_requires_valid_origin(password_agent,ops_env,monkeypatch):
    a,captured=password_agent
    app=FastAPI();app.include_router(appliance.router)
    def dispatch(data):
        try:return a.dispatch(data)
        except h.Rejected as e:raise HTTPException(e.status,str(e))
    monkeypatch.setattr(appliance,"relay",dispatch)
    def req(path,body,headers=ops_env):
        return asyncio.run(call(app,"POST","/api/appliance/password/"+path,headers,body))
    status,data=req("challenge",{})
    assert status==200
    nonce=json.loads(data)["nonce"]
    args={"nonce":nonce,"confirmation":"CHANGE","current_password":CURRENT,
          "new_password":NEW,"repeat_password":NEW}
    for bad in ({**args,"repeat_password":OTHER},{**args,"extra":CURRENT},
                {**args,"current_password":CURRENT*300}):
        status,body=req("execute",bad)
        assert status==400 and CURRENT.encode() not in body and NEW.encode() not in body and OTHER.encode() not in body
    for bad_headers in ({**ops_env,"Origin":"https://evil.example"},
                        {**ops_env,"Host":"evil.example"},
                        {**ops_env,"X-XCache-Operation":""}):
        status,body=req("execute",args,bad_headers)
        assert status==403 and CURRENT.encode() not in body
    monkeypatch.setenv("XCACHE_OPS_ORIGINS","http://192.168.50.10:8088")
    private={**ops_env,"Origin":"http://192.168.50.10:8088","Host":"192.168.50.10:8088"}
    assert req("execute",args,private)[0]==403
    assert captured==[]
    status,body=req("execute",args)
    assert status==202 and CURRENT.encode() not in body and NEW.encode() not in body
    wait_job(a,"succeeded")
    assert captured==[(CURRENT,NEW)]
    assert req("execute",args)[0]==409
