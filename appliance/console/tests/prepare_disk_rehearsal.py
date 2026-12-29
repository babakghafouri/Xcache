#!/usr/bin/python3
"""CI-only actual fixed worker, partition/filesystem/mount rehearsal, loop files only."""
import importlib.machinery
import importlib.util
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path
from contextlib import nullcontext

here=Path(__file__).resolve().parents[1]
loader=importlib.machinery.SourceFileLoader("prepare_disk",str(here/"xcache-prepare-disk"))
spec=importlib.util.spec_from_loader(loader.name,loader)
mod=importlib.util.module_from_spec(spec)
loader.exec_module(mod)

if os.geteuid()!=0 or os.environ.get("GITHUB_ACTIONS")!="true" or not os.environ.get("RUNNER_TEMP"):
    raise SystemExit("CI disposable fixtures only.")

def cmd(*args):
    return subprocess.check_output(args,text=True).strip()

root=Path(os.environ["RUNNER_TEMP"]).resolve()

def fixture_planner(loop,image,fs):
    # Production requires root-approved by-id disk and protected ancestry.
    # This injected planner allows ONLY the exact created file-backed loop.
    if not re.fullmatch(r"/dev/loop\d+",loop) or not image.is_file():
        raise RuntimeError("Not a disposable loop file")
    if cmd("/usr/sbin/losetup","--noheadings","--output","BACK-FILE",loop)!=str(image):
        raise RuntimeError("Loop file identity changed")
    if not mod.blank(loop):
        raise ValueError("Nonblank fixture")
    return {"device_id":"wwn-test-loop","path":loop,"kernel_path":loop,
            "major":mod.number(loop),"size_bytes":image.stat().st_size,"filesystem":fs}

def worker_fixture(context_path):
    p=Path(context_path).resolve()
    if not p.is_relative_to(root) or not p.parent.name.startswith("xcache-prepare-"):
        raise RuntimeError("Not a reviewed disposable fixture")
    context=mod.secure_json(p)
    work=p.parent
    fs=context["filesystem"]
    if fs not in ("xfs","ext4"):
        raise RuntimeError("Invalid fixture")
    image=work/(fs+".img")
    loop=context["loop"]
    fstab=work/(fs+"-fstab")
    mount_root=work/(fs+"-mounts")
    def planner():
        return fixture_planner(loop,image,fs)
    def dispatcher(payload):
        return mod.json_dispatch(payload,config=lambda remote:{"remote":remote},
             planner=lambda _:planner(),executor=lambda plan,planner:mod.prepare(plan,planner=planner,
             fstab=fstab,mount_root=mount_root,reload_systemd=False),locker=nullcontext,
             runtime=work,consume_approval=lambda:(work/"consumed").touch())
    return mod.worker_main(spool=work,dispatcher=dispatcher)

if len(sys.argv)==3 and sys.argv[1]=="--worker-fixture":
    raise SystemExit(worker_fixture(sys.argv[2]))
if len(sys.argv)!=1:
    raise SystemExit("Usage: disposable fixture rehearsal")

# Reproduce the actual fixed worker's security profile in a transient CI-only
# unit, replacing only its entry point with the locked fixture injection.
unit=(here.parent.parent/"analytics/appliance/xcache-disk-prepare.service").read_text()
properties=[]
for line in unit.splitlines():
    if line.startswith(("User=","Group=","UMask=","TimeoutStartSec=","TimeoutStopSec=",
                        "NoNewPrivileges=","RestrictAddressFamilies=","CapabilityBoundingSet=",
                        "LockPersonality=","PrivateMounts=","PrivateDevices=")):
        properties.extend(("--property",line))

with tempfile.TemporaryDirectory(prefix="xcache-prepare-",dir=root) as work:
    work=Path(work)
    for fs in ("xfs","ext4"):
        image=work/(fs+".img")
        with image.open("xb") as file:
            file.truncate(768*1024**2)
        loop=cmd("/usr/sbin/losetup","--find","--show","--partscan",str(image))
        if not re.fullmatch(r"/dev/loop\d+",loop):
            raise RuntimeError("Not a disposable loop device")
        mount_root=work/(fs+"-mounts")
        fstab=work/(fs+"-fstab")
        fstab.write_text("# disposable fixture\n")
        original=fstab.read_bytes()
        context=work/"context.json"
        mod.atomic_write(context,json.dumps({"filesystem":fs,"loop":loop}).encode())
        def relay(payload):
            req=work/"disk-preparation-request.json"
            res=work/"disk-preparation-response.json"
            ident=secrets.token_hex(16)
            assert not req.exists() and not res.exists()
            mod.atomic_write(req,json.dumps({"request_id":ident,"payload":payload}).encode())
            subprocess.run(("/usr/bin/systemd-run","--wait","--collect","--pipe","--unit=xcache-prepare-ci-"+ident,
                "--property=Type=oneshot",*properties,"--setenv=GITHUB_ACTIONS=true",
                "--setenv=RUNNER_TEMP="+str(root),"/usr/bin/python3","-I",str(Path(__file__).resolve()),
                "--worker-fixture",str(context)),check=True,timeout=500)
            reply=mod.secure_json(res)
            assert reply["request_id"]==ident and not req.exists()
            res.unlink()
            return reply["reply"]
        try:
            status=relay({"op":"status"})["status"]
            assert status["available"] and status["filesystem"]==fs
            preview=relay({"op":"preview"})["preview"]
            response=relay({"op":"apply","token":preview["token"],"confirmation":preview["confirmation"]})
            assert response.get("ok"),response
            result=response["result"]
            assert (work/"consumed").exists()
            assert result["verified"] and not result["cache_enrolled"]
            assert result["filesystem"]==fs
            target=Path(result["mount"])
            # Most importantly this check runs OUTSIDE the exited worker:
            # the mount must be present in the host, not a private namespace.
            assert target.parent==mount_root and os.path.ismount(target)
            assert fstab.read_bytes().startswith(original)
            assert b"UUID="+result["uuid"].encode() in fstab.read_bytes()
            sentinel=target/"sentinel"
            sentinel.write_bytes(b"XCache disk preparation test\n")
            cmd("/usr/bin/sync")
            cmd("/usr/bin/umount",str(target))
            cmd("/usr/bin/mount","--fstab",str(fstab),str(target))
            assert sentinel.read_bytes()==b"XCache disk preparation test\n"
            cmd("/usr/bin/umount",str(target))
            try:
                fixture_planner(loop,image,fs)
                raise AssertionError("Prepared disk unexpectedly accepted as blank")
            except ValueError:
                pass
            (work/"consumed").unlink()
            print(fs+" fixed systemd worker, GPT, filesystem, host UUID mount persistence and nonblank rejection verified")
        finally:
            # Remove only this fixture's mounts and loop mapping.
            if mount_root.exists():
                for path in mount_root.iterdir():
                    if os.path.ismount(path):
                        cmd("/usr/bin/umount",str(path))
            cmd("/usr/sbin/losetup","--detach",loop)
