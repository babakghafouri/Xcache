#!/usr/bin/env python3
"""Real apt/dpkg rehearsal, disposable container ONLY."""
import datetime as dt
import email.utils
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

assert Path("/.dockerenv").exists() and os.geteuid() == 0, "disposable Docker only"
root = Path("/var/lib/xcache-os-upgrade")
assert not root.exists(), "must not overwrite an existing worker"
root.mkdir(mode=0o700)
bundle = root / "bundle"
bundle.mkdir(mode=0o700)
(bundle / "debs").mkdir(mode=0o700)
helper = Path("/usr/local/lib/xcache-ops/os-upgrade.py")
helper.parent.mkdir(exist_ok=True)
shutil.copyfile("/source/os-upgrade.py", helper)
helper.chmod(0o644)
plan = root / "approved.json"
state = root / "status.json"
activation = Path("/var/lib/xcache-ops/os-upgrade-activation.json")
activation.parent.mkdir(mode=0o700)

def run(args, ok=True, **kw):
    p = subprocess.run(args, text=True, capture_output=True, **kw)
    if (p.returncode == 0) != ok:
        print(p.stdout, p.stderr, flush=True)
        for path in (state, root/"diagnostic.log"):
            if path.exists(): print(path.name, path.read_text(), flush=True)
        raise AssertionError((args, p.returncode))
    return p.stdout

def filehash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def pkg_version():
    return run(["dpkg-query", "-W", "-f=${Version}", "reviewed-fixture"]).strip()

def invoke(ok=True, bad_activation=False):
    if plan.exists():
        activation.write_text(json.dumps({"id":os.urandom(16).hex(), "plan_sha":"0"*64 if bad_activation else filehash(plan),
                                          "expires":int(time.time())+60}))
        activation.chmod(0o600)
    return run(["/usr/bin/python3", "-I", str(helper), "--apply"], ok)

def approval(x):
    plan.write_text(json.dumps(x))
    plan.chmod(0o600)

def build(tmp, version):
    d = tmp / version
    (d / "DEBIAN").mkdir(parents=True)
    (d / "usr/share/reviewed-fixture").mkdir(parents=True)
    (d / "DEBIAN/control").write_text(f"""Package: reviewed-fixture
Version: {version}
Architecture: all
Maintainer: Test <test@example.invalid>
Description: Disposable apt transaction fixture
""")
    (d / "usr/share/reviewed-fixture/version").write_text(version)
    deb = tmp / (version + ".deb")
    run(["dpkg-deb", "--build", str(d), str(deb)])
    return deb

with tempfile.TemporaryDirectory() as directory:
    tmp = Path(directory)
    prior = build(tmp, "1.0")
    newer = build(tmp, "2.0")
    run(["dpkg", "-i", str(prior)])
    assert pkg_version() == "1.0"
    # The fixture has its own identity and a local throwaway signing key.
    # No production repo keys, approval material, or data are present.
    Path("/etc/machine-id").write_text("a" * 32 + "\n")
    gpg = tmp / "gpg"
    gpg.mkdir(mode=0o700)
    gargs = ["gpg", "--no-options", "--batch", "--homedir", str(gpg)]
    run(gargs + ["--passphrase", "", "--quick-gen-key", "Reviewed fixture <test@example.invalid>", "ed25519", "sign", "0"])
    public = subprocess.check_output(gargs + ["--export"])
    (bundle / "keyring.gpg").write_bytes(public)
    digest = filehash(newer)
    (bundle / "debs" / (digest + ".deb")).write_bytes(newer.read_bytes())
    index_path = "main/binary-amd64/Packages"
    index = bundle / "Packages"
    index.write_text(f"""Package: reviewed-fixture
Version: 2.0
Architecture: all
Filename: pool/main/reviewed-fixture.deb
Size: {newer.stat().st_size}
SHA256: {digest}
Description: Disposable fixture

""")
    arch = run(["dpkg", "--print-architecture"]).strip()
    index_path = f"main/binary-{arch}/Packages"
    present = dt.datetime.now(dt.timezone.utc)
    release = bundle / "Release"
    release.write_text(f"""Origin: XCache disposable test
Label: XCache disposable test
Codename: noble
Suite: noble
Date: {email.utils.format_datetime(present - dt.timedelta(minutes=1))}
Valid-Until: {email.utils.format_datetime(present + dt.timedelta(hours=1))}
Architectures: {arch}
Components: main
SHA256:
 {filehash(index)} {index.stat().st_size} {index_path}
""")
    run(gargs + ["--detach-sign", "--output", str(bundle / "Release.gpg"), str(release)])
    now = int(time.time())
    initial = run(["dpkg-query", "-W", "-f=${binary:Package}\\t${Version}\\n"])
    p = {"machine_id":"a"*32, "os_id":"ubuntu", "codename":"noble", "arch":arch,
         "expires":now+1800, "reviewed":now,
         "recovery":{"snapshot_id":"disposable-ci-only", "console_verified":True, "disks_verified":True,
                     "isolated_rehearsal_verified":True},
         "status_sha256":filehash(Path("/var/lib/dpkg/status")), "release_sha256":filehash(release),
         "keyring_sha256":filehash(bundle/"keyring.gpg"), "packages_path":index_path,
         "packages":[{"name":"reviewed-fixture","from":"1.0","to":"2.0","arch":"all",
                      "sha256":digest,"size":newer.stat().st_size}]}
    # Refusals must leave dpkg inventory and approval untouched.
    bad = {**p, "recovery":{**p["recovery"],"console_verified":False}}
    approval(bad); invoke(False)
    assert pkg_version() == "1.0" and plan.exists()
    assert json.loads(state.read_text())["phase"] == "refused"
    bad = {**p, "packages":[{**p["packages"][0],"name":"openssh-server"}]}
    approval(bad); invoke(False); assert pkg_version() == "1.0" and plan.exists()
    approval(p)
    # The worker must reject a plan swapped after the browser confirmation.
    invoke(False, bad_activation=True); assert pkg_version() == "1.0" and plan.exists()
    activation.unlink()
    ready = json.loads(run(["/usr/bin/python3","-I",str(helper),"--status"]))
    assert ready["supported"] and ready["plan_sha"] == filehash(plan) and ready["package_count"] == 1
    package = bundle/"debs"/(digest+".deb")
    package.write_bytes(b"X"+newer.read_bytes()[1:])
    invoke(False); assert pkg_version() == "1.0" and plan.exists()
    package.write_bytes(newer.read_bytes())
    # Even metadata matching a root-supplied digest must verify its signature.
    signature = bundle/"Release.gpg"
    original_sig = signature.read_bytes()
    signature.write_bytes(b"corrupted")
    invoke(False); assert pkg_version() == "1.0" and plan.exists()
    signature.write_bytes(original_sig)
    # A configured generic APT hook must not execute in the isolated worker.
    hook = Path("/etc/apt/apt.conf.d/99-xcache-fixture-forbidden")
    hook.write_text('DPkg::Pre-Invoke { "touch /tmp/forbidden-apt-hook"; };')
    output = invoke()
    print(output)
    result = json.loads(state.read_text())
    assert result["phase"] == "completed" and result["percent"] == 100 and result["verified"]
    assert pkg_version() == "2.0" and not plan.exists() and not (root/"active.json").exists()
    assert Path("/usr/share/reviewed-fixture/version").read_text() == "2.0"
    assert not Path("/tmp/forbidden-apt-hook").exists()
    expected = initial.replace("reviewed-fixture\t1.0\n", "reviewed-fixture\t2.0\n")
    assert run(["dpkg-query", "-W", "-f=${binary:Package}\\t${Version}\\n"]) == expected
    assert len(list(root.glob("consumed-*.json"))) == 1
    invoke(False)
    assert json.loads(state.read_text())["phase"] == "completed"
    print("Signed exact same-release upgrade, unrelated package preservation and one-use rejection: PASS")
