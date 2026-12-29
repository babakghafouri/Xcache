#!/usr/bin/env python3
"""Root-reviewed paired web release transaction. Not installed automatically.

Only exact Ed25519 signed stable release artifacts enter this source-only
worker. An independently reviewed root plan and enrolled immutable Compose
baseline are required. No package updates, source execution, or data migration.
"""
import argparse
import base64
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time

WORKDIR = Path("/opt/xcache-analytics/analytics")
PLAN = Path("/etc/xcache/product-update-plan.json")
STATE = Path("/var/lib/xcache-ops")
PUBLIC_KEY = Path("/etc/xcache/product-release-public.pem")
CHANNEL_POLICY = Path("/etc/xcache/product-channel-policy.json")
DOCKER = "/usr/bin/docker"
PROJECT = "lancache-analytics"
KINDS = ("backend","frontend")
TARGETS = {kind: PROJECT+"-"+kind+"-1" for kind in KINDS}
OVERRIDE = "docker-compose.product-update.yml"
PEER_OVERRIDE = "docker-compose.collector-update.yml"
PEER_REPO = "ghcr.io/babakghafouri/xcache-collector"
ALLOWED = {"docker-compose.yml","docker-compose.override.yml","docker-compose.operations.yml",OVERRIDE,PEER_OVERRIDE}
HEX = re.compile(r"[a-f0-9]{64}\Z")
JOB = re.compile(r"[a-f0-9]{32}\Z")
IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}\Z")
TERMINAL = {"completed","rolled_back","failed_before_change","recovery_required"}

class Refused(Exception):
    pass


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def trusted_dirs(path):
    for directory in path.parents:
        st = directory.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
            raise Refused("Untrusted directory")


def read(path, limit=2*1024*1024, private=False):
    trusted_dirs(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_nlink != 1
                or st.st_mode & (0o077 if private else 0o022) or st.st_size > limit):
            raise Refused("Untrusted file")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            raw = handle.read(limit+1)
        if len(raw) > limit:
            raise Refused("File too large")
        return raw
    finally:
        os.close(fd)


def atomic(path, raw):
    trusted_dirs(path)
    fd, temporary = tempfile.mkstemp(prefix=".xcache-update-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def run(argv, timeout):
    return subprocess.run(argv, check=False, timeout=timeout, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, cwd="/",
                          env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin", "HOME":"/root",
                               "LANG":"C", "DOCKER_HOST":"unix:///var/run/docker.sock"})



def protocol_source():
    # Source use in isolated CI only. No installation or API registration
    # until a root-owned separately pinned helper/protocol has been reviewed.
    path=Path("/usr/local/lib/xcache-ops/release_protocol.py") if Path(__file__).resolve()==Path("/usr/local/lib/xcache-ops/product-update.py") else Path(__file__).resolve().parents[1]/"common"/"release_protocol.py"
    spec=importlib.util.spec_from_file_location("release_protocol",path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def override_bytes(images):
    return ("services:\n"+"".join("  "+kind+":\n    image: "+images[kind]["ref"]+"\n" for kind in KINDS)).encode()


class Worker:
    def __init__(self, workdir=WORKDIR, plan=PLAN, state=STATE, public=PUBLIC_KEY,
                 protocol=None, repos=None, runner=run, now=time.time, sleep=time.sleep, health_timeout=120, channel_policy_sha=None, peer_repo=PEER_REPO):
        self.workdir,self.plan_path,self.state,self.public=map(Path,(workdir,plan,state,public))
        self.p=protocol or protocol_source()
        self.repos=repos or self.p.IMAGE_REPOS  # isolated test constructor only
        self.runner,self.now,self.sleep=runner,now,sleep
        self.health_timeout=health_timeout
        self.channel_policy_sha=channel_policy_sha
        self.peer_repo=peer_repo
        self.marker=self.state/"product-update-state.json"
        self.override=self.workdir/OVERRIDE

    def call(self,argv,timeout=15):
        result=self.runner(tuple(argv),timeout)
        if result.returncode or len(result.stdout)>2*1024*1024:
            raise Refused("Fixed command failed")
        return result.stdout.strip()

    def signed(self,stem):
        manifest=read(self.plan_path.parent/(stem+".json"),8192,private=True)
        signature=read(self.plan_path.parent/(stem+".sig"),64,private=True)
        return self.verify_signed(manifest,signature)

    def verify_signed(self,manifest,signature):
        key=read(self.public,4096)
        if len(signature)!=64:
            raise Refused("Missing Ed25519 release signature")
        with tempfile.TemporaryDirectory(prefix="xcache-signature-",dir=self.state) as tmp:
            root=Path(tmp)
            for path,content in ((root/"key",key),(root/"manifest",manifest),(root/"signature",signature)):
                atomic(path,content)
            if "ED25519" not in self.call(["/usr/bin/openssl","pkey","-pubin","-in",str(root/"key"),"-text","-noout"]):
                raise Refused("Unexpected release key")
            self.call(["/usr/bin/openssl","pkeyutl","-verify","-rawin","-pubin","-inkey",str(root/"key"),
                       "-in",str(root/"manifest"),"-sigfile",str(root/"signature")])
        data=self.p.validate(self.p.decode(manifest),self.repos)
        if self.p.canonical(data)!=manifest:
            raise Refused("Noncanonical signed manifest")
        return data,sha(manifest)

    def plan(self):
        raw=read(self.plan_path,16384,private=True)
        plan=json.loads(raw)
        fields={"schema","profile","expires_at","snapshot","previous_sha","candidate_sha","container_ids","files",
                "env_sha","config_sha","schema_fingerprint"}
        if self.channel_policy_sha:fields.add("channel_policy_sha")
        if (not isinstance(plan,dict) or set(plan)!=fields or type(plan["schema"]) is not int or plan["schema"]!=1
                or plan["profile"]!="reviewed-legacy-web-v1" or type(plan["expires_at"]) is not int
                or not self.now()<plan["expires_at"]<=self.now()+86400
                or plan["snapshot"]!="RECOVERY TESTED AND SNAPSHOT VERIFIED"
                or (self.channel_policy_sha and plan.get("channel_policy_sha")!=self.channel_policy_sha)):
            raise Refused("Root-reviewed expiring recovery plan required")
        if any(not isinstance(plan[k],str) or not HEX.fullmatch(plan[k]) for k in ("previous_sha","candidate_sha","env_sha","config_sha","schema_fingerprint")):
            raise Refused("Unreviewed digest")
        if (not isinstance(plan["container_ids"],dict) or set(plan["container_ids"])!=set(KINDS)
                or any(not isinstance(v,str) or not HEX.fullmatch(v) for v in plan["container_ids"].values())):
            raise Refused("Invalid running pair identity")
        files=plan["files"]
        if not isinstance(files,list) or not 2<=len(files)<=len(ALLOWED):
            raise Refused("Invalid file scope")
        names=[]
        for row in files:
            if (not isinstance(row,dict) or set(row)!={"name","sha256"} or row["name"] not in ALLOWED
                    or not isinstance(row["sha256"],str) or not HEX.fullmatch(row["sha256"])):
                raise Refused("Unapproved Compose file")
            names.append(row["name"])
        if (names[0]!="docker-compose.yml" or len(set(names))!=len(names) or
                (names[-2:]!=[OVERRIDE,PEER_OVERRIDE] if PEER_OVERRIDE in names else names[-1]!=OVERRIDE)):
            raise Refused("Exact enrolled disjoint product/collector override order required")
        previous,oldsha=self.signed("previous")
        candidate,newsha=self.signed("candidate")
        if (oldsha!=plan["previous_sha"] or newsha!=plan["candidate_sha"] or oldsha==newsha
                or previous["schema_fingerprint"]!=candidate["schema_fingerprint"]
                or candidate["schema_fingerprint"]!=plan["schema_fingerprint"]
                or candidate["commit"]==previous["commit"]
                or tuple(map(int,candidate["version"][1:].split(".")))<=tuple(map(int,previous["version"][1:].split(".")))):
            raise Refused("Schema fingerprint or forward-only signed release proof differs")
        if read(self.override)!=override_bytes(previous["images"]):
            raise Refused("Enrolled override changed")
        self.check_files(plan)
        return plan,previous,candidate,sha(raw)

    def check_files(self,plan,include_override=True):
        for row in plan["files"]:
            if (include_override or row["name"]!=OVERRIDE) and sha(read(self.workdir/row["name"]))!=row["sha256"]:
                raise Refused("Reviewed Compose files changed")
        if any(row["name"]==PEER_OVERRIDE for row in plan["files"]):
            self.peer_reference()
        if sha(read(self.workdir/".env",private=True))!=plan["env_sha"]:
            raise Refused("Reviewed environment changed")

    def peer_reference(self):
        raw=read(self.workdir/PEER_OVERRIDE)
        try:
            text=raw.decode("ascii")
        except UnicodeError:raise Refused("Invalid peer override")
        match=re.fullmatch(r"services:\n  collector:\n    image: ("+re.escape(self.peer_repo)+r"@sha256:[a-f0-9]{64})\n",text)
        if not match:raise Refused("Peer override may contain only one pinned Collector image")
        return match.group(1)

    def verify_peer(self,plan,config):
        if not any(row["name"]==PEER_OVERRIDE for row in plan["files"]):return
        ref=self.peer_reference()
        if config["services"]["collector"].get("image")!=ref:raise Refused("Collector peer override mismatch")
        objects=json.loads(self.call([DOCKER,"container","inspect",PROJECT+"-collector-1"]))
        images=json.loads(self.call([DOCKER,"image","inspect",ref]))
        if len(objects)!=1 or len(images)!=1:raise Refused("Collector peer identity unavailable")
        obj=objects[0];labels=obj.get("Config",{}).get("Labels") or {};state=obj.get("State",{})
        paths=",".join(str(self.workdir/r["name"]) for r in plan["files"])
        if (obj.get("Config",{}).get("Image")!=ref or obj.get("Image")!=images[0].get("Id") or ref not in (images[0].get("RepoDigests") or []) or
                labels.get("com.docker.compose.project")!=PROJECT or labels.get("com.docker.compose.service")!="collector" or
                labels.get("com.docker.compose.project.working_dir")!=str(self.workdir) or
                labels.get("com.docker.compose.project.config_files")!=paths or
                not state.get("Running") or state.get("Health",{}).get("Status")!="healthy"):
            raise Refused("Collector peer is not the enrolled healthy service")

    def state_value(self):
        try:
            value=json.loads(read(self.marker,16384,private=True))
        except FileNotFoundError:
            return None
        if not isinstance(value,dict) or not JOB.fullmatch(value.get("job","")):
            raise Refused("Invalid durable state")
        return value

    def status(self):
        existing=None
        try:
            existing=self.state_value()
            if existing and existing.get("phase") not in TERMINAL-{"recovery_required"}:
                raise Refused("Previous operation needs recovery")
            _,_,candidate,token=self.plan()
            safe=not existing or existing.get("plan_sha")!=token
            return {"supported":safe,"plan_sha":token if safe else None,"candidate_sha":sha(self.p.canonical(candidate)) if safe else None,
                    "job":existing and {"id":existing["job"],"phase":existing.get("phase")}}
        except Exception:
            return {"supported":False,"plan_sha":None,"candidate_sha":None,"job":existing and {"id":existing.get("job"),"phase":existing.get("phase")}}

    def stage(self,record,phase):
        record.update(phase=phase,updated_at=int(self.now()))
        atomic(self.marker,canonical(record))

    def compose(self,plan,last=None):
        args=[DOCKER,"compose","--project-directory",str(self.workdir),"--project-name",PROJECT,
              "--env-file",str(self.workdir/".env")]
        for row in plan["files"]:
            path=last if last is not None and row["name"]==OVERRIDE else self.workdir/row["name"]
            args+=["-f",str(path)]
        return args

    def config(self,plan,last=None):
        obj=json.loads(self.call(self.compose(plan,last)+["config","--format","json"],30))
        if obj.get("name")!=PROJECT:
            raise Refused("Project mismatch")
        for kind in KINDS:
            service=obj["services"][kind]
            health=service.get("healthcheck",{})
            if (service.get("privileged") or service.get("network_mode")=="host" or service.get("pid")=="host"
                    or service.get("ipc")=="host" or service.get("cap_add") or service.get("devices")
                    or not isinstance(health,dict) or health.get("disable") or not health.get("test")):
                raise Refused("Unsupported web service authority or health scope")
            for mount in service.get("volumes",[]):
                if kind!="backend" or not isinstance(mount,dict) or mount.get("read_only") is not True:
                    raise Refused("Writable or unknown web storage scope")
        return obj

    def inspect(self,kind):
        values=json.loads(self.call([DOCKER,"container","inspect",TARGETS[kind]]))
        if not isinstance(values,list) or len(values)!=1:
            raise Refused("Web identity unavailable")
        return values[0]

    def image(self,kind,release):
        row=release["images"][kind]
        values=json.loads(self.call([DOCKER,"image","inspect",row["ref"]]))
        if len(values)!=1 or values[0].get("Id")!=row["id"]:
            raise Refused("Exact image digest mismatch")
        config=values[0].get("Config",{})
        labels=config.get("Labels") or {}
        if (config.get("Volumes") or labels.get("org.opencontainers.image.revision")!=release["commit"]
                or labels.get("org.opencontainers.image.source")!=self.p.WEB
                or labels.get("org.opencontainers.image.version")!=release["version"]
                or labels.get("org.xcache.schema-fingerprint")!=release["schema_fingerprint"]):
            raise Refused("Image metadata or implicit storage scope mismatch")

    def identity(self,plan,kind,release,original=False):
        obj=self.inspect(kind)
        row=release["images"][kind]
        labels=obj.get("Config",{}).get("Labels") or {}
        paths=",".join(str(self.workdir/r["name"]) for r in plan["files"])
        host=obj.get("HostConfig",{})
        if (obj.get("Image")!=row["id"] or obj.get("Config",{}).get("Image")!=row["ref"]
                or (original and obj.get("Id")!=plan["container_ids"][kind])
                or any(kind!="backend" or m.get("RW") is not False for m in obj.get("Mounts",[]))
                or host.get("Privileged") or host.get("NetworkMode")=="host" or host.get("PidMode")=="host"
                or host.get("IpcMode")=="host" or host.get("CapAdd") or host.get("Devices")
                or labels.get("com.docker.compose.project")!=PROJECT or labels.get("com.docker.compose.service")!=kind
                or labels.get("com.docker.compose.project.working_dir")!=str(self.workdir)
                or labels.get("com.docker.compose.project.config_files")!=paths):
            raise Refused("Web service identity/scope changed")
        state=obj.get("State",{})
        return bool(state.get("Running") and state.get("Health",{}).get("Status")=="healthy")

    def healthy(self,plan,release,original=False):
        return all(self.identity(plan,kind,release,original) for kind in KINDS)

    def wait(self,plan,release):
        deadline=time.monotonic()+self.health_timeout
        while time.monotonic()<deadline:
            try:
                if self.healthy(plan,release):return
            except Refused:pass
            self.sleep(1)
        raise Refused("Web-pair health check failed")

    def siblings(self):
        rows=self.call([DOCKER,"ps","-a","--no-trunc","--format","{{.ID}}|{{.Names}}"]).splitlines()
        result={}
        for line in rows:
            value,sep,name=line.partition("|")
            if not sep or not HEX.fullmatch(value) or not name:raise Refused("Container inventory unavailable")
            if name not in TARGETS.values():result[name]=value
        return result

    def replace(self,plan,release):
        # Backend must be ready before starting the Frontend that depends on it.
        for kind in KINDS:
            self.call(self.compose(plan)+["up","-d","--no-deps","--no-build","--pull","never","--force-recreate",kind],120)
            deadline=time.monotonic()+self.health_timeout
            while time.monotonic()<deadline:
                try:
                    if self.identity(plan,kind,release):break
                except Refused:pass
                self.sleep(1)
            else:raise Refused("Web service failed its health check")

    def apply(self,token,job):
        if not HEX.fullmatch(token) or not JOB.fullmatch(job):raise Refused("Invalid job identity")
        trusted_dirs(self.state/"lock")
        lockfd=os.open(self.state/"maintenance.lock",os.O_CREAT|os.O_NOFOLLOW|os.O_RDWR,0o600)
        try:
            st=os.fstat(lockfd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_nlink!=1 or st.st_mode&0o077:
                raise Refused("Invalid lock")
            fcntl.flock(lockfd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            return self.execute(token,job)
        finally:os.close(lockfd)

    def execute(self,token,job):
        if self.status().get("plan_sha")!=token:raise Refused("Absent, changed, or consumed plan")
        plan,old,new,token2=self.plan()
        if token!=token2:raise Refused("Plan changed")
        record={"job":job,"plan_sha":token,"previous":old,"candidate":new}
        if self.channel_policy_sha:
            record.update(channel_policy_sha=self.channel_policy_sha,
                previous_sig=base64.b64encode(read(self.plan_path.parent/"previous.sig",64,private=True)).decode(),
                candidate_sig=base64.b64encode(read(self.plan_path.parent/"candidate.sig",64,private=True)).decode())
        backup=self.state/("product-rollback-"+job+".yml")
        temp=self.state/("product-candidate-"+job+".yml")
        changed=False
        try:
            self.stage(record,"preflight")
            old_cfg=self.config(plan)
            self.verify_peer(plan,old_cfg)
            if sha(canonical(old_cfg))!=plan["config_sha"] or not self.healthy(plan,old,True):
                raise Refused("Baseline changed")
            for kind in KINDS:
                if old_cfg["services"][kind].get("image")!=old["images"][kind]["ref"]:
                    raise Refused("Baseline reference changed")
                self.image(kind,old)
            before=self.siblings()
            expected=json.loads(canonical(old_cfg))
            for kind in KINDS:expected["services"][kind]["image"]=new["images"][kind]["ref"]
            atomic(temp,override_bytes(new["images"]))
            if canonical(self.config(plan,temp))!=canonical(expected):
                raise Refused("Effective Compose changes more than image pair")
            self.stage(record,"protecting")
            atomic(backup,override_bytes(old["images"]))
            for kind in KINDS:self.call([DOCKER,"image","tag",old["images"][kind]["id"],"xcache-rollback/"+kind+":"+job])
            self.stage(record,"pulling")
            for kind in KINDS:
                self.call([DOCKER,"pull",new["images"][kind]["ref"]],300)
                self.image(kind,new)
            if (self.plan()[3]!=token or not self.healthy(plan,old,True) or self.siblings()!=before
                    or sha(canonical(self.config(plan)))!=plan["config_sha"]):
                raise Refused("Preflight no longer matches")
            self.stage(record,"replacing")
            changed=True
            atomic(self.override,override_bytes(new["images"]))
            if canonical(self.config(plan))!=canonical(expected):raise Refused("Candidate config changed")
            self.replace(plan,new)
            self.stage(record,"verifying")
            self.wait(plan,new)
            self.check_files(plan,False)
            if self.siblings()!=before or canonical(self.config(plan))!=canonical(expected):
                raise Refused("Unexpected service or configuration change")
            self.stage(record,"completed")
            return 0
        except Exception:
            if not changed:
                self.stage(record,"failed_before_change")
                return 1
            try:
                self.stage(record,"rolling_back")
                self.check_files(plan,False)
                saved=read(backup,private=True)
                if saved!=override_bytes(old["images"]) or read(self.override) not in (saved,override_bytes(new["images"])):
                    raise Refused("Unknown rollback config")
                # Never overwrite unrelated externally replaced containers.
                if self.siblings()!=before:raise Refused("Sibling identity changed")
                for kind in KINDS:
                    obj=self.inspect(kind)
                    release=old if obj.get("Image")==old["images"][kind]["id"] else new
                    self.identity(plan,kind,release)
                    self.image(kind,old)
                atomic(self.override,saved)
                if sha(canonical(self.config(plan)))!=plan["config_sha"]:raise Refused("Unknown rollback baseline")
                self.replace(plan,old)
                self.wait(plan,old)
                if self.siblings()!=before:raise Refused("Sibling identity changed")
                self.stage(record,"rolled_back")
            except Exception:
                self.stage(record,"recovery_required")
            return 1
        finally:
            temp.unlink(missing_ok=True)


def decode_bundle(raw64,sig64):
    if (not isinstance(raw64,str) or not 1<=len(raw64)<=5500 or
            not isinstance(sig64,str) or len(sig64)!=88):
        raise Refused("Invalid release bundle length")
    raw=base64.b64decode(raw64,validate=True)
    sig=base64.b64decode(sig64,validate=True)
    if not 1<=len(raw)<=4096 or len(sig)!=64:
        raise Refused("Invalid release bundle bytes")
    return raw,sig


class Channel:
    """Once-enrolled stable policy, no routine host-console pull.

    Root enrollment is deliberately separate and never performed by CI or
    the Web API. Only the exact publisher-signed same-fingerprint pair
    and a healthy unchanged local scope may generate a short-lived plan.
    """
    def __init__(self, workdir=WORKDIR, state=STATE, public=PUBLIC_KEY,
                 policy=CHANNEL_POLICY, protocol=None, repos=None, runner=run,
                 now=time.time, sleep=time.sleep, health_timeout=120, peer_repo=PEER_REPO):
        self.policy_path=Path(policy)
        self.state=Path(state)
        self.stage_dir=self.state/"product-channel"
        self.worker=Worker(workdir,self.stage_dir/"plan.json",state,public,protocol=protocol,
                           repos=repos,runner=runner,now=now,sleep=sleep,health_timeout=health_timeout,peer_repo=peer_repo)
        self.p=self.worker.p

    @staticmethod
    def scope_hash(config,peer=False):
        normalized=json.loads(canonical(config))
        for kind in KINDS+(("collector",) if peer else ()):normalized["services"][kind]["image"]="APPROVED-SIGNED-IMAGE"
        return sha(canonical(normalized))

    def policy(self):
        raw=read(self.policy_path,16384,private=True)
        obj=json.loads(raw)
        fields={"schema","profile","public_sha","baseline_sha","schema_fingerprint","files","env_sha","scope_sha","recovery"}
        if (not isinstance(obj,dict) or set(obj)!=fields or type(obj["schema"]) is not int or obj["schema"]!=1
                or obj["profile"]!="reviewed-stable-web-v1" or obj["recovery"]!="LEGACY VM AND SNAPSHOT RECOVERY REHEARSED"
                or any(not isinstance(obj[k],str) or not HEX.fullmatch(obj[k]) for k in
                    ("public_sha","baseline_sha","schema_fingerprint","env_sha","scope_sha"))
                or sha(read(self.worker.public,4096))!=obj["public_sha"]):
            raise Refused("Stable channel is not root-enrolled")
        rows=obj["files"]
        if not isinstance(rows,list) or not 1<=len(rows)<len(ALLOWED):raise Refused("Invalid policy Compose scope")
        names=[]
        for row in rows:
            if (not isinstance(row,dict) or set(row)!={"name","sha256"} or row["name"] not in ALLOWED-{OVERRIDE}
                    or (row["sha256"] is not None if row["name"]==PEER_OVERRIDE else not isinstance(row["sha256"],str) or not HEX.fullmatch(row["sha256"]))):
                raise Refused("Invalid policy file")
            names.append(row["name"])
        if names[0]!="docker-compose.yml" or len(set(names))!=len(names) or (PEER_OVERRIDE in names and names[-1]!=PEER_OVERRIDE):
            raise Refused("Invalid policy file ordering")
        self.worker.channel_policy_sha=sha(raw)
        trusted_dirs(self.stage_dir/"plan.json")
        st=self.stage_dir.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid!=0 or st.st_mode&0o077:
            raise Refused("Private channel state required")
        return obj,sha(raw)

    def baseline(self,policy,policy_sha):
        record=self.worker.state_value()
        if record and record.get("phase") not in TERMINAL-{"recovery_required"}:
            raise Refused("Interrupted transaction requires recovery")
        if record and record.get("channel_policy_sha")==policy_sha:
            key="candidate" if record["phase"]=="completed" else "previous"
            raw=self.p.canonical(record[key]);sig=base64.b64decode(record[key+"_sig"],validate=True)
        else:
            raw=read(self.policy_path.parent/"channel-baseline.json",4096,private=True)
            sig=read(self.policy_path.parent/"channel-baseline.sig",64,private=True)
            if sha(raw)!=policy["baseline_sha"]:raise Refused("Root-reviewed baseline differs")
        old,token=self.worker.verify_signed(raw,sig)
        if old["schema_fingerprint"]!=policy["schema_fingerprint"]:
            raise Refused("Baseline schema fingerprint differs")
        return old,raw,sig,token

    def review(self,raw64,sig64,write=False):
        obj,policy_sha=self.policy()
        old,oldraw,oldsig,oldsha=self.baseline(obj,policy_sha)
        raw,sig=decode_bundle(raw64,sig64)
        candidate,candidate_sha=self.worker.verify_signed(raw,sig)
        if (candidate["schema_fingerprint"]!=obj["schema_fingerprint"]
                or candidate["commit"]==old["commit"]
                or tuple(map(int,candidate["version"][1:].split(".")))<=tuple(map(int,old["version"][1:].split(".")))):
            raise Refused("Release requires separate migration approval or is not newer")
        if read(self.worker.override)!=override_bytes(old["images"]):
            raise Refused("Enrolled product override differs")
        peer=any(row["name"]==PEER_OVERRIDE for row in obj["files"])
        managed=[{"name":OVERRIDE,"sha256":sha(read(self.worker.override))}]
        if peer:
            self.worker.peer_reference()
            managed.append({"name":PEER_OVERRIDE,"sha256":sha(read(self.worker.workdir/PEER_OVERRIDE))})
        plan={"schema":1,"profile":"reviewed-legacy-web-v1","expires_at":int(self.worker.now())+180,
              "snapshot":"RECOVERY TESTED AND SNAPSHOT VERIFIED","previous_sha":oldsha,"candidate_sha":candidate_sha,
              "channel_policy_sha":policy_sha,
              "files":[row for row in obj["files"] if row["name"]!=PEER_OVERRIDE]+managed,
              "env_sha":obj["env_sha"],"schema_fingerprint":obj["schema_fingerprint"],
              "container_ids":{k:self.worker.inspect(k)["Id"] for k in KINDS}}
        self.worker.check_files(plan)
        candidate_config=self.worker.config(plan)
        self.worker.verify_peer(plan,candidate_config)
        if self.scope_hash(candidate_config,peer)!=obj["scope_sha"] or not self.worker.healthy(plan,old,True):
            raise Refused("Enrolled local scope or current web health changed")
        for kind in KINDS:
            if candidate_config["services"][kind].get("image")!=old["images"][kind]["ref"]:
                raise Refused("Enrolled effective baseline changed")
            self.worker.image(kind,old)
        plan["config_sha"]=sha(canonical(candidate_config))
        result={"supported":True,"plan_sha":None,"candidate_sha":candidate_sha,"job":self.worker.status().get("job")}
        if write:
            # No Docker mutation. Plan is only usable for the exact root
            # policy and signed candidate; actual execution needs actor
            # nonce + explicit UPDATE and independent recovery checkbox.
            for name,data in (("previous.json",oldraw),("previous.sig",oldsig),("candidate.json",raw),("candidate.sig",sig)):
                atomic(self.stage_dir/name,data)
            atomic(self.stage_dir/"plan.json",canonical(plan))
            result=self.worker.status()
            if not result["supported"] or result["candidate_sha"]!=candidate_sha:
                raise Refused("Prepared plan not verified")
        return result

    def apply(self,token,job):
        # Re-evaluate the root policy and current baseline at execution, not
        # only when the challenge was issued. No external mutable plan can
        # authorize a different candidate.
        candidate=read(self.stage_dir/"candidate.json",4096,private=True)
        signature=read(self.stage_dir/"candidate.sig",64,private=True)
        reviewed=self.review(base64.b64encode(candidate).decode(),base64.b64encode(signature).decode())
        current=self.worker.status()
        if current["plan_sha"]!=token or reviewed["candidate_sha"]!=current["candidate_sha"]:
            raise Refused("Enrolled policy or prepared plan changed")
        return self.worker.apply(token,job)

def main():
    if os.geteuid()!=0 or Path(__file__).resolve()!=Path("/usr/local/lib/xcache-ops/product-update.py"):
        raise SystemExit("Fixed root-enrolled product worker required")
    parser=argparse.ArgumentParser()
    parser.add_argument("--status",action="store_true")
    parser.add_argument("--apply",nargs=2,metavar=("PLAN_SHA","JOB_ID"))
    parser.add_argument("--channel-check",nargs=2,metavar=("MANIFEST_B64","SIGNATURE_B64"))
    parser.add_argument("--channel-prepare",nargs=2,metavar=("MANIFEST_B64","SIGNATURE_B64"))
    args=parser.parse_args()
    if sum(map(bool,(args.status,args.apply,args.channel_check,args.channel_prepare)))!=1:
        parser.error("Choose one fixed product operation")
    enrolled=CHANNEL_POLICY.exists() or CHANNEL_POLICY.is_symlink()
    channel=Channel() if enrolled else None
    worker=channel.worker if channel else Worker()
    if args.status:
        if channel:
            try:channel.policy()
            except Exception:pass
        print(json.dumps(worker.status(),separators=(",",":")))
        return 0
    if args.channel_check or args.channel_prepare:
        try:
            if channel is None:raise Refused("Channel not enrolled")
            result=channel.review(*(args.channel_check or args.channel_prepare),write=bool(args.channel_prepare))
        except Exception:
            result={"supported":False,"plan_sha":None,"candidate_sha":None,"job":worker.status().get("job")}
        print(json.dumps(result,separators=(",",":")))
        return 0
    try:return (channel or worker).apply(*args.apply)
    except Exception:return 1


if __name__=="__main__":
    raise SystemExit(main())
