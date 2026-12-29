#!/usr/bin/env python3
"""Real Docker/Compose rehearsal on an isolated GitHub-hosted CI VM.

Creates only synthetic stateless Frontend images and a sibling container;
no production paths, data, host service upgrades, or customer data.
"""
import importlib.util
import grp
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import urllib.request

assert os.geteuid()==0
source=Path(__file__).resolve().parents[1]/"frontend-update.py"
spec=importlib.util.spec_from_file_location("frontend_update",source)
worker_module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker_module)
w=worker_module
assert not subprocess.check_output(["docker","ps","-aq","--filter","label=com.docker.compose.project="+w.PROJECT],text=True).strip(), "Isolated runner required"
# GitHub runner's /opt may be writable by its setup user; do not loosen
# production trusted-parent validation just for the fixture.
root=Path(tempfile.mkdtemp(prefix="xcache-test-frontend-",dir="/var/lib"))
work=root/"analytics"
state=Path("/var/lib/xcache-update-ci-state-"+str(os.getpid()))
work.mkdir(mode=0o700)
state.mkdir(mode=0o700)
sandbox_helper=root/"frontend-update.py"
shutil.copyfile(source,sandbox_helper)
sandbox_helper.chmod(0o644)
planfile=root/"plan.json"
registry="xcache-update-fixture-registry"
repository="127.0.0.1:5000/xcache/frontend"
base=work/"docker-compose.yml"
override=work/w.OVERRIDE
env=work/".env"
env.touch(mode=0o600)
worker=w.Worker(work,planfile,state,health_timeout=15)
stack=["docker","compose","--project-directory",str(work),"--project-name",w.PROJECT,
       "--env-file",str(env),"-f",str(base),"-f",str(override)]

def cli(*args):
    return subprocess.check_output(args,text=True).strip()

def make_image(tag, ready):
    build=root/("image-"+tag)
    build.mkdir()
    (build/"Dockerfile").write_text("FROM busybox:1.36.1\n" +
        ("RUN touch /ready\n" if ready else "RUN rm -f /ready\n") +
        "LABEL org.opencontainers.image.revision="+tag+"\nCMD [\"sleep\",\"86400\"]\n")
    ref=repository+":"+tag
    cli("docker","build","-t",ref,str(build))
    cli("docker","push",ref)
    digests=json.loads(cli("docker","image","inspect","--format","{{json .RepoDigests}}",ref))
    return next(d for d in digests if d.startswith(repository+"@sha256:"))

def sandbox_apply(token,job,expected):
    # Exercise the actual xcache-ops.service restrictions; only substitute
    # fixture path/state-directory names and omit unrelated writable paths.
    # No CAP_NET_ADMIN/RAW or AF_INET privileges are added.
    unit=(source.parent/"xcache-ops.service").read_text()
    required={"User","Group","UMask","StateDirectoryMode","NoNewPrivileges","ProtectSystem",
              "ProtectHome","PrivateTmp","ProtectKernelTunables","ProtectKernelModules",
              "ProtectControlGroups","RestrictAddressFamilies","CapabilityBoundingSet","LockPersonality"}
    properties=[line for line in unit.splitlines() if "=" in line and line.split("=",1)[0] in required]
    assert {line.split("=",1)[0] for line in properties}==required
    properties+=["ReadWritePaths="+str(work),"StateDirectory="+state.name]
    program="""import importlib.util,sys
from pathlib import Path
spec=importlib.util.spec_from_file_location('frontend_update',sys.argv[1])
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
worker=m.Worker(Path(sys.argv[2]),Path(sys.argv[3]),Path(sys.argv[4]),health_timeout=15)
print('sandbox worker started; root plan ready:',worker.status()['supported'],flush=True)
raise SystemExit(worker.apply(sys.argv[5],sys.argv[6]))
"""
    unitname="xcache-update-ci-"+str(os.getpid())+"-"+job[:8]+".service"
    cmd=["systemd-run","--wait","--pipe","--service-type=exec",
         "--unit="+unitname]+["--property="+prop for prop in properties]+[
         "/usr/bin/python3","-I","-B","-c",program,str(sandbox_helper),str(work),str(planfile),str(state),token,job]
    result=subprocess.run(cmd,check=False)
    if result.returncode!=expected:
        print("Sandbox operation failed at confirmed stage:",worker.status().get("job"),"returncode",result.returncode,flush=True)
        subprocess.run(["systemctl","status",unitname,"--no-pager"],check=False)
        subprocess.run(["journalctl","-u",unitname,"--no-pager","-n","40"],check=False)
        raise AssertionError("Unexpected sandbox worker exit result")
    subprocess.run(["systemctl","reset-failed",unitname],check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def approve(previous,candidate):
    # These are generated, reviewed fixtures, not a way to enroll the live stack.
    current=worker.inspect()
    plan={"schema":1,"profile":"legacy","expires_at":int(time.time())+600,
          "previous":previous,"candidate":candidate,"container_id":current["Id"],"image_id":current["Image"],
          "files":[{"name":p.name,"sha256":w.sha(w.read(p))} for p in (base,override)],
          "env_sha":w.sha(w.read(env,private=True))}
    plan["config_sha"]=w.sha(w.canonical(worker.config(plan)))
    w.atomic(planfile,w.canonical(plan))
    return w.sha(w.read(planfile,private=True))

created_group=False
try:
    # Production installer already enrolls GID 10001. A fresh runner does not.
    # Recreate that prerequisite rather than weakening the service's Group.
    try:
        grp.getgrgid(10001)
    except KeyError:
        cli("groupadd","--gid","10001","xcache-update-ci")
        created_group=True
    cli("docker","run","-d","--name",registry,"-p","127.0.0.1:5000:5000","registry:2")
    for i in range(40):
        try:
            with urllib.request.urlopen("http://127.0.0.1:5000/v2/",timeout=1) as response:
                if response.status==200: break
        except Exception:
            time.sleep(.5)
    else: raise AssertionError("Fixture registry unavailable")
    old=make_image("previous",True)
    good=make_image("candidate",True)
    bad=make_image("unhealthy",False)
    base.write_text("name: "+w.PROJECT+"\nservices:\n  frontend:\n    image: "+old+
        "\n    stop_grace_period: 1s\n    healthcheck:\n      test: [CMD-SHELL, 'test -f /ready']\n      interval: 1s\n      timeout: 1s\n      retries: 1\n  sibling:\n    stop_grace_period: 1s\n    image: "+old+"\n")
    override.write_bytes(w.override_bytes(old))
    cli(*stack,"up","-d","--no-build")
    fixture={"files":[{"name":base.name},{"name":override.name}]}
    worker.wait_healthy(fixture,old,worker.inspected_image(old))
    sibling_before=worker.siblings()
    token=approve(old,good)
    assert worker.status()["supported"] is True
    # A changed root-reviewed environment must refuse the job.
    env.write_text("FIXTURE=changed\n")
    assert worker.status()["supported"] is False
    env.write_text("")
    assert worker.status()["plan_sha"]==token
    sandbox_apply(token,"1"*32,0)
    assert worker.status()["job"]["phase"]=="completed"
    assert worker.healthy(fixture,good,worker.inspected_image(good))
    assert worker.siblings()==sibling_before
    assert override.read_bytes()==w.override_bytes(good)
    assert (state/("frontend-rollback-"+"1"*32+".yml")).read_bytes()==w.override_bytes(old)
    assert worker.status()["supported"] is False
    token2=approve(good,bad)
    assert worker.status()["supported"] is True
    sandbox_apply(token2,"2"*32,1)
    assert worker.status()["job"]["phase"]=="rolled_back"
    assert worker.healthy(fixture,good,worker.inspected_image(good))
    assert worker.siblings()==sibling_before
    assert override.read_bytes()==w.override_bytes(good)
    assert worker.status()["supported"] is False
    print("Synthetic healthy pinned update and unhealthy health-check rollback verified under host-agent sandbox; sibling not recreated.")
finally:
    subprocess.run(stack+["down","--remove-orphans"],check=False)
    subprocess.run(["docker","rm","-f",registry],check=False)
    shutil.rmtree(root,ignore_errors=True)
    shutil.rmtree(state,ignore_errors=True)
    if created_group:
        subprocess.run(['groupdel','xcache-update-ci'],check=False)
