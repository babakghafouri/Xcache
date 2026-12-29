"""Legacy profile tests use only synthetic data and fake host commands."""
import json
import time
from types import SimpleNamespace
import pytest
from appliance import host_agent as h

UUID = "12345678-1234-1234-1234-1234567890ab"

class Runner:
    def __init__(self):
        self.calls = []
        self.guard = True
        self.boot = True
        self.mount = UUID
    def __call__(self, argv, timeout=90):
        self.calls.append(tuple(argv))
        if "findmnt" in argv[0]:
            out = "/dev/sdb" if "SOURCE" in argv else "xfs " + self.mount
        elif "is-active" in argv:
            out = "active" if self.guard else "inactive"
        elif "is-enabled" in argv:
            out = "enabled" if self.guard else "disabled"
        elif argv[0]=="/usr/bin/systemctl" and "show" in argv:
            out = "docker.service multi-user.target"
        elif "inspect" in argv:
            out = "always true" if self.boot else "no true"
        elif "ps" in argv:
            out = "lancache\trunning\n"
        elif argv[:5] == ("/usr/sbin/ip","-j","-4","route","show"):
            out = json.dumps([{"dst":"default","dev":"ens34","gateway":"192.0.2.1","prefsrc":"192.0.2.5","metric":10}])
        elif argv[:5] == ("/usr/sbin/ip","-j","-4","address","show"):
            out = json.dumps([{"ifname":"ens34","addr_info":[{"family":"inet","scope":"global","local":"192.0.2.5","prefixlen":24}]}])
        elif "lsblk" in argv[0]:
            out = json.dumps({"blockdevices":[{"type":"disk","path":"/dev/sda","size":300000,
                       "mountpoints":[None],"children":[{"type":"part","path":"/dev/sda1","size":250000,"mountpoints":["/"]}]},
                       {"type":"disk","path":"/dev/sdb","size":900000,"mountpoints":["/mnt/lancache"]}]})
        else:
            out = ""
        return SimpleNamespace(returncode=0, stdout=out)

@pytest.fixture
def setup(tmp_path):
    files = {h.LEGACY_COMPOSE: b"services: {}\n", h.LEGACY_GUARD: b"Before=docker.service\n"}
    profile = {"schema":1,"mount_uuid":UUID,"approved":{p:h.digest(v) for p,v in files.items()}}
    run = Runner()
    def reader(path):
        return files[str(path)]
    def writer(path, data):
        if data is None: files.pop(path, None)
        else: files[path] = data
    agent = h.LegacyAgent(tmp_path, profile, runner=run, reader=reader, writer=writer,
                          boot=lambda:"fixture", delay=lambda _:None)
    return agent, run, files, profile

def wait_job(agent, expected):
    until = time.monotonic() + 3
    while time.monotonic() < until:
        with agent.lock:
            if agent.jobs and agent.jobs[-1]["state"] == expected:
                return agent.jobs[-1]
        time.sleep(0.01)
    raise AssertionError(agent.jobs)

def test_profile_validated_and_unknown_files_rejected(setup):
    _,_,_,profile = setup
    for extra in ["/etc/shadow", "/opt/xcache-analytics/analytics/.env"]:
        bad = profile | {"approved": profile["approved"] | {extra:"0"*64}}
        with pytest.raises(ValueError):
            h.validate_legacy_profile(bad)

def test_legacy_restart_uses_existing_container_only_and_rechecks_guard(setup):
    agent,runner,_,_ = setup
    nonce=agent.challenge("operator","restart","lancache")["nonce"]
    agent.submit("operator","restart","lancache",nonce,"")
    wait_job(agent,"succeeded")
    assert ("/usr/bin/docker","restart","--time","20","lancache") in runner.calls
    assert h.RESTART["lancache"] not in runner.calls
    with pytest.raises(h.Rejected):
        agent.challenge("operator","restart","analytics")
    with pytest.raises(h.Rejected):
        agent.dispatch({"op":"storage_execute","actor":"operator","nonce":"a"*64,"confirmation":"GROW "+UUID})
    runner.guard=False
    with pytest.raises(h.Rejected):
        agent.challenge("operator","restart","lancache")

def test_reboot_blocked_when_restart_policy_not_verified(setup):
    agent,runner,_,_ = setup
    runner.boot=False
    with pytest.raises(h.Rejected):
        agent.challenge("operator","reboot","host")
    assert not agent.status("operator")["reboot_supported"]
    assert not any("reboot" in argv for argv in runner.calls)

def test_signed_backup_restore_only_approved_compose_no_restart(setup):
    agent,runner,files,profile = setup
    nonce=agent.challenge("operator","backup","configuration")["nonce"]
    job=agent.submit("operator","backup","configuration",nonce,"")
    wait_job(agent,"succeeded")
    archive=(agent.backups/(job["id"]+".zip")).read_bytes()
    files[h.LEGACY_COMPOSE]=b"services: {new: {}}\n"
    preview=agent.restore_preview("operator",h.digest(archive),len(archive))
    assert preview["signed"] and preview["has_changes"] and preview["nonce"]
    assert len(preview["files"])==1
    assert preview["files"][0]["path"]==h.ARCHIVE_NAMES[h.LEGACY_COMPOSE]
    agent.restore_submit("operator",preview["nonce"],"RESTORE")
    wait_job(agent,"succeeded")
    assert h.digest(files[h.LEGACY_COMPOSE])==profile["approved"][h.LEGACY_COMPOSE]
    assert ("/usr/bin/docker","compose","--project-directory","/opt/lancache","-f",h.LEGACY_COMPOSE,"config","--quiet") in runner.calls
    assert not any("restart" in argv for argv in runner.calls)

def test_changed_backup_file_rejected_instead_of_archiving_unknown_data(setup):
    agent,_,files,_=setup
    files[h.LEGACY_COMPOSE]=b"unreviewed data"
    with pytest.raises(OSError):
        agent.backup("a"*32)
    assert not agent.status("operator")["backup_supported"]

def test_legacy_storage_read_only(setup,monkeypatch):
    agent,_,_,_=setup
    monkeypatch.setattr(h.os,"statvfs",lambda path:SimpleNamespace(f_frsize=1,f_bsize=1,f_blocks=500,f_bfree=300,f_bavail=280))
    data=agent.storage_status()
    assert data["volume"]["device"]=="/dev/sdb"
    assert data["volume"]["filesystem_bytes"]==500 and data["volume"]["used_bytes"]==200
    assert data["volume"]["available_bytes"]==280 and data["volume"]["can_grow"] is False
    assert {d["role"] for d in data["disks"]}=={"system","cache"}
    assert all(not x["supported"] and not x["available"] for x in data["operations"].values())

def test_legacy_advanced_network_runtime_only(setup,monkeypatch):
    agent,runner,_,_=setup
    monkeypatch.setattr(agent,"admin_ready",lambda kind:False)
    data = agent.network_status()
    assert data["interface"]=="ens34"
    assert data["current"]["address"]=="192.0.2.5/24"
    assert data["current"]["gateway"]=="192.0.2.1"
    assert data["configured"]["mode"]=="unknown"
    assert not data["preview_supported"] and not data["web_apply"]
    with pytest.raises(h.Rejected):
        agent.network_preview({"mode":"dhcp"})
    assert not any("apply" in argv for argv in runner.calls)
