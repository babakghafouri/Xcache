#!/usr/bin/env python3
"""Real paired Docker update and rollback on isolated CI, not production."""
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

assert os.geteuid()==0 and os.environ.get("GITHUB_ACTIONS")=="true"
source=Path(__file__).resolve().parents[1]/"product-update.py"
spec=importlib.util.spec_from_file_location("product_update",source)
w=importlib.util.module_from_spec(spec);spec.loader.exec_module(w)
p=w.protocol_source()
root=Path(tempfile.mkdtemp(prefix="xcache-test-pair-",dir="/var/lib"))
work=root/"analytics";state=root/"state";planfile=root/"plan.json";public=root/"pub.pem"
work.mkdir(mode=0o700);state.mkdir(mode=0o700)
sandbox_source=root/"product-update.py"
shutil.copyfile(source,sandbox_source)
sandbox_protocol=root/"release_protocol.py"
shutil.copyfile(source.parents[1]/"common"/"release_protocol.py",sandbox_protocol)
repos={k:"127.0.0.1:5000/xcache/"+k for k in w.KINDS}
worker=w.Worker(work,planfile,state,public,protocol=p,repos=repos,health_timeout=15)
registry="xcache-pair-fixture-registry"
base=work/"docker-compose.yml";override=work/w.OVERRIDE;env=work/".env"
env.touch(mode=0o600)
db=root/"schema.txt";db.write_text("synthetic schema v1; untouched\n")
stack=["docker","compose","--project-directory",str(work),"--project-name",w.PROJECT,
       "--env-file",str(env),"-f",str(base),"-f",str(override)]

def cli(*args):
    return subprocess.check_output(args,text=True).strip()

def make_release(version,commit,healthy=True,fingerprint="4"*64):
    images={}
    for kind in w.KINDS:
        build=root/(kind+version)
        build.mkdir()
        (build/"Dockerfile").write_text("FROM busybox:1.36\n"+("RUN touch /ready\n" if healthy or kind=="backend" else "")+"CMD [\"sleep\",\"86400\"]\n")
        tag=repos[kind]+":"+version
        cli("docker","build","--label","org.opencontainers.image.revision="+commit,
            "--label","org.opencontainers.image.version="+version,
            "--label","org.opencontainers.image.source="+p.WEB,
            "--label","org.xcache.schema-fingerprint="+fingerprint,"-t",tag,str(build))
        cli("docker","push",tag)
        refs=json.loads(cli("docker","image","inspect","--format","{{json .RepoDigests}}",tag))
        ref=next(r for r in refs if r.startswith(repos[kind]+"@sha256:"))
        images[kind]={"ref":ref,"id":cli("docker","image","inspect","--format","{{.Id}}",ref)}
    return {"schema":1,"repository":p.REPOSITORY,"version":version,"commit":commit,
            "published_at":"2026-12-29T12:00:00Z","scope":"legacy-web-v1","images":images,
            "schema_fingerprint":fingerprint,"tests":{k:i for i,k in enumerate(p.WORKFLOWS,1)}}

def signed(name,release):
    path=root/(name+".json")
    w.atomic(path,p.canonical(release));sig=root/(name+".sig")
    cli("openssl","pkeyutl","-sign","-rawin","-inkey",str(root/"priv.pem"),"-in",str(path),"-out",str(sig))
    sig.chmod(0o600)
    return w.sha(path.read_bytes())

def approve(old,new):
    plan={"schema":1,"profile":"reviewed-legacy-web-v1","expires_at":int(time.time())+600,
          "snapshot":"RECOVERY TESTED AND SNAPSHOT VERIFIED","previous_sha":signed("previous",old),
          "candidate_sha":signed("candidate",new),"container_ids":{k:worker.inspect(k)["Id"] for k in w.KINDS},
          "files":[{"name":f.name,"sha256":w.sha(w.read(f))} for f in (base,override)],
          "env_sha":w.sha(w.read(env,private=True)),"schema_fingerprint":old["schema_fingerprint"]}
    plan["config_sha"]=w.sha(w.canonical(worker.config(plan)))
    w.atomic(planfile,w.canonical(plan))
    return w.sha(w.read(planfile,private=True))

def sandbox_apply(token,job,expected):
    unit=(source.parent/"xcache-ops.service").read_text()
    required={"User","Group","UMask","StateDirectoryMode","NoNewPrivileges","ProtectSystem",
              "ProtectHome","PrivateTmp","ProtectKernelTunables","ProtectKernelModules",
              "ProtectControlGroups","RestrictAddressFamilies","CapabilityBoundingSet","LockPersonality"}
    properties=[line for line in unit.splitlines() if "=" in line and line.split("=",1)[0] in required]
    assert {line.split("=",1)[0] for line in properties}==required
    properties+=["ReadWritePaths="+str(work)+" "+str(state)]
    program="""import importlib.util,sys
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod
w=load('product_update',sys.argv[1]);p=load('release_protocol',sys.argv[2])
repos={k:'127.0.0.1:5000/xcache/'+k for k in w.KINDS}
worker=w.Worker(*sys.argv[3:7],protocol=p,repos=repos,health_timeout=15)
raise SystemExit(worker.apply(sys.argv[7],sys.argv[8]))
"""
    # Real exact service protection (fixture paths only); network pulls are
    # performed by Docker daemon via UNIX socket, not by the helper process.
    unitname="xcache-pair-ci-"+str(os.getpid())+"-"+job[:8]+".service"
    result=subprocess.run(["systemd-run","--wait","--pipe","--service-type=exec","--unit="+unitname]+
        ["--property="+prop for prop in properties]+["/usr/bin/python3","-I","-B","-c",program,
          str(sandbox_source),str(sandbox_protocol),str(work),str(planfile),str(state),str(public),token,job],check=False)
    if result.returncode!=expected:
        print("Unexpected paired transaction stage:",worker.status(),flush=True)
        subprocess.run(["journalctl","-u",unitname,"--no-pager","-n","40"],check=False)
        raise AssertionError("Unexpected sandbox return")
    subprocess.run(["systemctl","reset-failed",unitname],check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

created_group=False
try:
    try:grp.getgrgid(10001)
    except KeyError:
        cli("groupadd","--gid","10001","xcache-pair-ci")
        created_group=True
    assert not cli("docker","ps","-aq","--filter","label=com.docker.compose.project="+w.PROJECT)
    cli("openssl","genpkey","-algorithm","ED25519","-out",str(root/"priv.pem"))
    cli("openssl","pkey","-in",str(root/"priv.pem"),"-pubout","-out",str(public))
    cli("docker","run","-d","--name",registry,"-p","127.0.0.1:5000:5000","registry:2")
    for i in range(40):
        try:
            with urllib.request.urlopen("http://127.0.0.1:5000/v2/",timeout=1) as response:
                if response.status==200:break
        except Exception:time.sleep(.5)
    else:raise AssertionError("Fixture registry unavailable")
    old=make_release("v1.0.0","1"*40)
    good=make_release("v1.0.1","2"*40)
    bad=make_release("v1.0.2","3"*40,False)
    text="name: "+w.PROJECT+"\nservices:\n"
    for kind in w.KINDS:
        text+="  "+kind+":\n    image: "+old["images"][kind]["ref"]+"\n    stop_grace_period: 1s\n    healthcheck:\n      test: [CMD-SHELL, 'test -f /ready']\n      interval: 1s\n      timeout: 1s\n      retries: 1\n"
        if kind=="backend":text+="    volumes:\n      - "+str(db)+":/schema.txt:ro\n"
    text+="  clickhouse:\n    image: "+old["images"]["backend"]["ref"]+"\n    stop_grace_period: 1s\n    volumes:\n      - "+str(db)+":/schema.txt:ro\n  collector:\n    image: "+old["images"]["backend"]["ref"]+"\n    stop_grace_period: 1s\n"
    base.write_text(text);override.write_bytes(w.override_bytes(old["images"]))
    cli(*stack,"up","-d","--no-build")
    worker.wait({"files":[{"name":base.name},{"name":override.name}]},old)
    siblings=worker.siblings();before=db.read_bytes()
    token=approve(old,good)
    assert worker.status()["plan_sha"]==token
    env.write_text("MUTATED=1\n")
    assert not worker.status()["supported"]
    env.write_text("")
    # A signed but schema-incompatible candidate, or tampered signature, may
    # never start a replacement or modify the enrolled config.
    incompatible={**good,"schema_fingerprint":"9"*64}
    approve(old,incompatible)
    assert not worker.status()["supported"]
    # An unexpected writable mount must be refused independently of its
    # reviewed file hashes.
    original_base=base.read_text()
    base.write_text(original_base.replace(":/schema.txt:ro",":/schema.txt:rw",1))
    try:
        try:
            approve(old,good)
        except w.Refused:
            pass
        else:
            raise AssertionError("Writable Backend mount accepted")
    finally:
        base.write_text(original_base)
    token=approve(old,good)
    sig=root/"candidate.sig";original=sig.read_bytes();w.atomic(sig,b"x"*64)
    assert not worker.status()["supported"]
    w.atomic(sig,original)
    sandbox_apply(token,"1"*32,0)
    assert worker.status()["job"]["phase"]=="completed"
    assert worker.siblings()==siblings and db.read_bytes()==before
    assert override.read_bytes()==w.override_bytes(good["images"])
    token2=approve(good,bad)
    sandbox_apply(token2,"2"*32,1)
    assert worker.status()["job"]["phase"]=="rolled_back",worker.status()
    assert override.read_bytes()==w.override_bytes(good["images"])
    assert worker.siblings()==siblings and db.read_bytes()==before
    worker.wait({"files":[{"name":base.name},{"name":override.name}]},good)
    print("Signed same-schema pair replaced, unhealthy pair rolled back; synthetic database bytes and sibling IDs unchanged.")
finally:
    subprocess.run(stack+["down","--remove-orphans"],check=False)
    subprocess.run(["docker","rm","-f",registry],check=False)
    shutil.rmtree(root,ignore_errors=True)
    if created_group:subprocess.run(["groupdel","xcache-pair-ci"],check=False)
