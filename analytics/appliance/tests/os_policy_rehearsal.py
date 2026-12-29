#!/usr/bin/env python3
"""Signed once-enrolled routine + SYNTHETIC kernel update in disposable Ubuntu."""
import datetime as dt
import email.utils
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import hashlib
import re

assert Path("/.dockerenv").exists() and os.geteuid()==0
root=Path("/var/lib/xcache-policy-update");root.mkdir(mode=0o700)
ops=Path("/var/lib/xcache-ops");ops.mkdir(mode=0o700)
etc=Path("/etc/xcache");etc.mkdir(mode=0o700)
helper=Path("/usr/local/lib/xcache-ops");helper.mkdir(parents=True)
for name in ("os-policy-update.py","os-upgrade.py"):
    shutil.copyfile("/source/"+name,helper/name);(helper/name).chmod(0o644)
spec=importlib.util.spec_from_file_location("policy_fixture",helper/"os-policy-update.py")
w=importlib.util.module_from_spec(spec);spec.loader.exec_module(w)

def run(args,**kw):
    p=subprocess.run(args,text=True,capture_output=True,**kw)
    if p.returncode:
        print(p.stdout,p.stderr,flush=True)
        raise AssertionError((args,p.returncode))
    return p.stdout

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def ver(name):return run(["dpkg-query","-W","-f=${Version}",name]).strip()
def activate(kind,action,pin):
    a={"id":os.urandom(16).hex(),"kind":kind,"action":action,"pin":pin,"expires":int(time.time())+60}
    w.json_write(w.ACTIVATION,a)
    return a
def stage(kind,action,bad=False):
    pin=sha(w.POLICY if action=="prepare" else w.prepared_path(kind))
    activate(kind,action,"0"*64 if bad else pin)
    try:
        with w.lock():
            if action=="prepare":w.prepare(kind)
            else:w.apply()
    except Exception:
        if bad:
            w.ACTIVATION.unlink(missing_ok=True)
            return
        for path in (w.STATE,w.ROOT/"diagnostic.log"):
            if path.exists():print(path.read_text(),flush=True)
        raise
    assert not bad,"mismatched activation accepted"

def build(root,name,version,depends="",kernel=None):
    d=root/(name+"-"+version); (d/"DEBIAN").mkdir(parents=True)
    (d/"usr/share"/name).mkdir(parents=True)
    ctl=f"Package: {name}\nVersion: {version}\nArchitecture: all\nMaintainer: Test <test@example.invalid>\nDescription: disposable fixture\n"
    if depends:ctl+="Depends: "+depends+"\n"
    (d/"DEBIAN/control").write_text(ctl)
    (d/"usr/share"/name/"version").write_text(version)
    if kernel:
        (d/"boot").mkdir()
        (d/"boot"/("vmlinuz-"+kernel)).write_bytes(b"fixture image "+kernel.encode())
        (d/"boot"/("initrd.img-"+kernel)).write_bytes(b"fixture initrd "+kernel.encode())
        (d/"lib/modules"/kernel).mkdir(parents=True)
        (d/"lib/modules"/kernel/"fixture").write_text("NOT A REAL KERNEL")
        script=d/"DEBIAN/postinst"
        script.write_text("#!/bin/sh\nset -eu\nmkdir -p /boot/grub\nprintf '%s\\n' 'menuentry "+kernel+" {}' 'linux /boot/vmlinuz-"+kernel+"' 'initrd /boot/initrd.img-"+kernel+"' >> /boot/grub/grub.cfg\n")
        script.chmod(0o755)
    deb=root/(name+"_"+version+"_all.deb")
    run(["dpkg-deb","--build",str(d),str(deb)])
    return deb,ctl

with tempfile.TemporaryDirectory() as td:
    tmp=Path(td)
    Path("/etc/machine-id").write_text("b"*32+"\n")
    gpg=tmp/"gpg";gpg.mkdir(mode=0o700)
    gargs=["gpg","--no-options","--batch","--homedir",str(gpg)]
    run(gargs+["--passphrase","","--quick-gen-key","Disposable Ubuntu fixture <test@example.invalid>","ed25519","sign","0"])
    w.KEYRING=tmp/"keyring.gpg";w.KEYRING.write_bytes(subprocess.check_output(gargs+["--export"]))
    # Only the test can accept a local file repository. Production validation
    # still accepts official Ubuntu archive/security/ports hostnames only.
    repo=tmp/"repo";repo.mkdir();(repo/"pool").mkdir()
    uri="file:"+str(repo)
    assert not w.repo_url(uri) and w.repo_url("https://archive.ubuntu.com/ubuntu")
    w.repo_url=lambda value:value==uri
    old_kernel="9.9.8-fixture";new_kernel="9.9.9-fixture"
    w.running_release=lambda:old_kernel

    old_peer,_=build(tmp,"reviewed-peer","1.0")
    blocked_old,_=build(tmp,"reviewed-blocked","1.0")
    old,_=build(tmp,"reviewed-routine","1.0","reviewed-peer (= 1.0)")
    old_img,_=build(tmp,"linux-image-"+old_kernel,"1.0",kernel=old_kernel)
    old_meta,_=build(tmp,"linux-generic-fixture","1.0","linux-image-"+old_kernel+" (= 1.0)")
    run(["dpkg","-i",str(old_peer),str(old),str(blocked_old),str(old_img),str(old_meta)])
    old_finger=w.boot_artifacts(old_kernel)
    packages=[
        build(tmp,"reviewed-routine","2.0","reviewed-peer (= 2.0), reviewed-dependency (= 1.0)"),
        build(tmp,"reviewed-peer","2.0"),
        build(tmp,"reviewed-blocked","2.0","linux-generic-fixture (= 2.0)"),
        build(tmp,"reviewed-dependency","1.0"),
        build(tmp,"linux-generic-fixture","2.0","linux-image-"+new_kernel+" (= 1.0)"),
        build(tmp,"linux-image-"+new_kernel,"1.0",kernel=new_kernel),
    ]
    # Make the temp directory traversable by the APT sandbox; it contains only
    # disposable fixture data/private fixture key, the latter remains 0700.
    tmp.chmod(0o755)
    arch=run(["dpkg","--print-architecture"]).strip()
    package_data=[]
    for deb,ctl in packages:
        file=repo/"pool"/deb.name
        shutil.copyfile(deb,file)
        package_data.append(ctl+f"Filename: pool/{file.name}\nSize: {file.stat().st_size}\nSHA256: {sha(file)}\nInstalled-Size: 1\n\n")
    now=dt.datetime.now(dt.timezone.utc)
    codename=w.base.release_os()[1]
    for suite in (codename,codename+"-updates",codename+"-security"):
        d=repo/"dists"/suite;idx=d/"main"/("binary-"+arch)/"Packages"
        idx.parent.mkdir(parents=True);idx.write_text("".join(package_data))
        release=d/"Release"
        release.write_text(f"""Origin: Ubuntu
Label: Ubuntu
Suite: {suite}
Codename: {codename}
Date: {email.utils.format_datetime(now-dt.timedelta(minutes=1))}
Valid-Until: {email.utils.format_datetime(now+dt.timedelta(hours=1))}
Architectures: {arch}
Components: main
SHA256:
 {sha(idx)} {idx.stat().st_size} main/binary-{arch}/Packages
""")
        run(gargs+["--clearsign","--output",str(d/"InRelease"),str(release)])
    p={"machine_id":"b"*32,"codename":codename,"arch":arch,"archive":uri,"security":uri,
       "components":["main"],"keyring_sha256":sha(w.KEYRING),
       "recovery":{"independent_console_verified":True,"matching_vm_rehearsed":True,"restore_tested":True},
       "kernel":{"enabled":False,"boot_rollback_rehearsed":False}}
    w.json_write(w.POLICY,p)
    native_simulations=[]
    apt=w.apt
    def trace_apt(args,config,**kwargs):
        out=apt(args,config,**kwargs)
        if "-s" in args:native_simulations.append(out)
        return out
    w.apt=trace_apt
    before=w.inventory()
    stage("routine","prepare")
    assert w.inventory()==before
    plan=w.plan_record("routine")
    assert {x["name"] for x in plan["packages"]}=={"reviewed-routine","reviewed-dependency","reviewed-peer"}
    assert w.status()["plans"]["routine"]["count"]==3
    stage("routine","apply",bad=True)
    assert w.inventory()==before
    stage("routine","apply")
    assert ver("reviewed-routine")=="2.0" and ver("reviewed-dependency")=="1.0" and ver("reviewed-peer")=="2.0"
    # Record actual native solver annotations and ensure review AND offline
    # replay ran. The unit test covers APT3 tails regardless of APT minor build.
    assert len(native_simulations)>=3
    tails=[line for out in native_simulations for line in out.splitlines() if line.startswith("Inst ") and re.search(r"\) \[[^]]*\]$",line)]
    print("Native APT",run(["apt-get","--version"]).splitlines()[0],"annotated Inst lines",len(tails),flush=True)
    for line in tails:print(line,flush=True)
    assert ver("linux-generic-fixture")=="1.0" and ver("reviewed-blocked")=="1.0" and w.boot_artifacts(old_kernel)==old_finger
    assert w.status()["job"]["phase"]=="completed"
    # Separate kernel policy is genuinely unavailable until matching boot rollback
    # rehearsal is attested. CI enables it only for isolated synthetic fixtures.
    assert not w.status()["kernel_supported"]
    activate("kernel","prepare",sha(w.POLICY))
    try:
        with w.lock():w.prepare("kernel")
    except w.Refuse:w.ACTIVATION.unlink(missing_ok=True)
    else:raise AssertionError("disabled kernel accepted")
    p["kernel"]={"enabled":True,"boot_rollback_rehearsed":True};w.json_write(w.POLICY,p)
    before=w.inventory()
    stage("kernel","prepare")
    assert w.inventory()==before and w.boot_artifacts(old_kernel)==old_finger
    plan=w.plan_record("kernel")
    assert {x["name"] for x in plan["packages"]}=={"linux-generic-fixture","linux-image-"+new_kernel}
    stage("kernel","apply")
    assert ver("linux-generic-fixture")=="2.0" and ver("linux-image-"+new_kernel)=="1.0"
    assert ver("linux-image-"+old_kernel)=="1.0" and w.boot_artifacts(old_kernel)==old_finger
    assert w.status()["job"]["reboot_required"] and w.status()["job"]["percent"]==100
    assert w.running_release()==old_kernel,"must not reboot"
    # Once the separate kernel package dependency is satisfied, the blocked
    # routine root can be reviewed and installed without a new root enrollment.
    stage("routine","prepare")
    assert {x["name"] for x in w.plan_record("routine")["packages"]}=={"reviewed-blocked"}
    stage("routine","apply")
    assert ver("reviewed-blocked")=="2.0"
    stage("routine","prepare")
    assert w.status()["job"]["package_count"]==0 and sha(w.POLICY)==w.policy_pin()[1]
    print("Signed native APT preparation, routine dependency closure, one-time policy, independent synthetic kernel installation and old boot artifacts retained: PASS")
