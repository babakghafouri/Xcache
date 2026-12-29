#!/usr/bin/python3
"""CI-only actual partition/filesystem/mount rehearsal, using two sparse loop files."""
import importlib.machinery
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path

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
        def planner():
            # Production requires root-approved by-id disk and protected ancestry.
            # This injected planner allows ONLY the exact new file-backed loop.
            if cmd("/usr/sbin/losetup","--noheadings","--output","BACK-FILE",loop)!=str(image):
                raise RuntimeError("Loop file identity changed")
            if not mod.blank(loop):
                raise ValueError("Nonblank fixture")
            return {"device_id":"wwn-test-loop","path":loop,"kernel_path":loop,
                    "major":mod.number(loop),"size_bytes":image.stat().st_size,"filesystem":fs}
        try:
            consumed=[]
            kwargs=dict(config=lambda remote: {"remote":remote},planner=lambda _:planner(),
                        executor=lambda plan,planner:mod.prepare(plan,planner=planner,fstab=fstab,mount_root=mount_root,reload_systemd=False),
                        locker=nullcontext,runtime=work,consume_approval=lambda:consumed.append(True))
            status=mod.json_dispatch({"op":"status"},**kwargs)["status"]
            assert status["available"] and status["filesystem"]==fs
            preview=mod.json_dispatch({"op":"preview"},**kwargs)["preview"]
            response=mod.json_dispatch({"op":"apply","token":preview["token"],"confirmation":preview["confirmation"]},**kwargs)
            result=response["result"]
            assert consumed==[True]
            assert result["verified"] and not result["cache_enrolled"]
            assert result["filesystem"]==fs
            target=Path(result["mount"])
            assert target.parent==mount_root and os.path.ismount(target)
            assert fstab.read_bytes().startswith(original)
            assert b"UUID="+result["uuid"].encode() in fstab.read_bytes()
            # Verify actual persistence by unmounting and remounting using
            # only our fixture's own fstab, preserving a sentinel file.
            sentinel=target/"sentinel"
            sentinel.write_bytes(b"XCache disk preparation test\n")
            cmd("/usr/bin/sync")
            cmd("/usr/bin/umount",str(target))
            cmd("/usr/bin/mount","--fstab",str(fstab),str(target))
            assert sentinel.read_bytes()==b"XCache disk preparation test\n"
            cmd("/usr/bin/umount",str(target))
            try:
                planner()
                raise AssertionError("Prepared disk unexpectedly accepted as blank")
            except ValueError:
                pass
            print(fs+" GPT, filesystem, UUID mount persistence and nonblank rejection verified")
        finally:
            # Remove only this fixture's mounts and loop mapping.
            if mount_root.exists():
                for path in mount_root.iterdir():
                    if os.path.ismount(path):
                        cmd("/usr/bin/umount",str(path))
            cmd("/usr/sbin/losetup","--detach",loop)
