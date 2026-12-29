#!/usr/bin/env python3
"""XCache approved Frontend update worker v1.

No request-supplied paths, image references, shell commands or targets.
Root prepares an expiring plan and an already-enrolled final Compose override.
The worker protects and rolls back only the stateless Frontend; persistent
database/cache/collector state and OS package installation are outside scope.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time

WORKDIR = Path("/opt/xcache-analytics/analytics")
PLAN = Path("/etc/xcache/frontend-update-plan.json")
STATE = Path("/var/lib/xcache-ops")
DOCKER = "/usr/bin/docker"
PROJECT = "lancache-analytics"
TARGET = "lancache-analytics-frontend-1"
OVERRIDE = "docker-compose.frontend-update.yml"
ALLOWED = {"docker-compose.yml", "docker-compose.override.yml",
           "docker-compose.operations.yml", OVERRIDE}
HEX = re.compile(r"[a-f0-9]{64}\Z")
JOB = re.compile(r"[a-f0-9]{32}\Z")
IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}\Z")
IMAGE_REF = re.compile(r"([a-z0-9][a-z0-9._:/-]{1,218})@sha256:[a-f0-9]{64}\Z")
TERMINAL = {"completed", "rolled_back", "failed_before_change", "recovery_required"}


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


def override_bytes(image):
    if not IMAGE_REF.fullmatch(image):
        raise Refused("Invalid pinned reference")
    return ("services:\n  frontend:\n    image: " + image + "\n").encode()


def validate_plan(plan, now):
    fields = {"schema","profile","expires_at","previous","candidate","container_id",
              "image_id","files","env_sha","config_sha"}
    if (not isinstance(plan, dict) or set(plan) != fields or type(plan["schema"]) is not int
            or plan["schema"] != 1 or plan["profile"] != "legacy"
            or type(plan["expires_at"]) is not int or not now < plan["expires_at"] <= now+86400):
        raise Refused("Invalid or expired reviewed plan")
    previous, candidate = plan["previous"], plan["candidate"]
    if (not isinstance(previous,str) or not isinstance(candidate,str)
            or not IMAGE_REF.fullmatch(previous) or not IMAGE_REF.fullmatch(candidate)
            or previous == candidate or previous.split("@")[0] != candidate.split("@")[0]):
        raise Refused("A different pinned release from the same reviewed repository is required")
    for value, regex in ((plan["container_id"],HEX),(plan["image_id"],IMAGE_ID),
                         (plan["env_sha"],HEX),(plan["config_sha"],HEX)):
        if not isinstance(value,str) or not regex.fullmatch(value):
            raise Refused("Invalid reviewed identity")
    files = plan["files"]
    if not isinstance(files,list) or not 2 <= len(files) <= len(ALLOWED):
        raise Refused("Invalid Compose file list")
    names = []
    for item in files:
        if (not isinstance(item,dict) or set(item) != {"name","sha256"} or
                item["name"] not in ALLOWED or not isinstance(item["sha256"],str)
                or not HEX.fullmatch(item["sha256"])):
            raise Refused("Invalid reviewed Compose file")
        names.append(item["name"])
    if names[0] != "docker-compose.yml" or names[-1] != OVERRIDE or len(set(names)) != len(names):
        raise Refused("Already-enrolled final Frontend override is required")
    return plan


class Worker:
    def __init__(self, workdir=WORKDIR, plan=PLAN, state=STATE, runner=run,
                 now=time.time, sleep=time.sleep, health_timeout=120):
        # The CLI always uses fixed production paths. Constructor parameters
        # are only for disposable tests.
        self.workdir, self.plan_path, self.state = Path(workdir),Path(plan),Path(state)
        self.runner, self.now, self.sleep = runner,now,sleep
        self.health_timeout = health_timeout
        self.marker = self.state/"frontend-update-state.json"
        self.override = self.workdir/OVERRIDE

    def call(self, argv, timeout=15):
        result = self.runner(tuple(argv), timeout)
        if result.returncode or len(result.stdout) > 2*1024*1024:
            raise Refused("Fixed Docker command failed")
        return result.stdout.strip()

    def plan(self):
        raw = read(self.plan_path,16384,private=True)
        plan = validate_plan(json.loads(raw), self.now())
        if read(self.override) != override_bytes(plan["previous"]):
            raise Refused("Enrolled Frontend override changed")
        for entry in plan["files"]:
            if sha(read(self.workdir/entry["name"])) != entry["sha256"]:
                raise Refused("Reviewed Compose file changed")
        if sha(read(self.workdir/".env",private=True)) != plan["env_sha"]:
            raise Refused("Reviewed environment changed")
        return plan,sha(raw)

    def state_value(self):
        try:
            obj=json.loads(read(self.marker,16384,private=True))
        except FileNotFoundError:
            return None
        if not isinstance(obj,dict) or not JOB.fullmatch(obj.get("job","")):
            raise Refused("Invalid update recovery record")
        return obj

    def status(self):
        try:
            existing=self.state_value()
            safe = existing is None or existing.get("phase") in TERMINAL-{"recovery_required"}
            plan, token = self.plan()
            supported = bool(safe and (not existing or existing.get("plan_sha") != token))
            return {"supported":supported, "plan_sha":token if supported else None,
                    "job":({"id":existing["job"],"phase":existing.get("phase")} if existing else None)}
        except Exception:
            # A stale/consumed plan is normal after a successful update, but
            # confirmed stage information remains available after reconnect.
            try: existing=self.state_value()
            except Exception: existing=None
            return {"supported":False, "plan_sha":None,
                    "job":({"id":existing["job"],"phase":existing.get("phase")} if existing else None)}

    def stage(self, record, phase):
        record.update(phase=phase,updated_at=int(self.now()))
        atomic(self.marker,canonical(record))

    def compose(self, plan, last=None):
        args=[DOCKER,"compose","--project-directory",str(self.workdir),"--project-name",PROJECT,
              "--env-file",str(self.workdir/".env")]
        for item in plan["files"]:
            path=last if last is not None and item["name"]==OVERRIDE else self.workdir/item["name"]
            args+=["-f",str(path)]
        return args

    def config(self, plan, last=None):
        obj=json.loads(self.call(self.compose(plan,last)+["config","--format","json"],30))
        service=obj.get("services",{}).get("frontend",{})
        health=service.get("healthcheck",{})
        if (obj.get("name") != PROJECT or not isinstance(service,dict) or service.get("volumes")
                or service.get("privileged") or service.get("network_mode")=="host"
                or service.get("pid")=="host" or service.get("ipc")=="host" or service.get("cap_add")
                or not isinstance(health,dict) or health.get("disable") or not health.get("test")):
            raise Refused("Only stateless, health-checked Frontend may be updated")
        return obj

    def inspect(self):
        values=json.loads(self.call([DOCKER,"container","inspect",TARGET]))
        if not isinstance(values,list) or len(values)!=1:
            raise Refused("Frontend identity unavailable")
        return values[0]

    def inspected_image(self, image):
        values=json.loads(self.call([DOCKER,"image","inspect",image]))
        if (not isinstance(values,list) or len(values)!=1
                or not IMAGE_ID.fullmatch(values[0].get("Id",""))):
            raise Refused("Pinned image unavailable")
        if values[0].get("Config",{}).get("Volumes"):
            raise Refused("Image has implicit persistent volumes")
        return values[0]["Id"]

    def verify_identity(self, obj, plan, image, image_id, original=False):
        labels=obj.get("Config",{}).get("Labels") or {}
        paths=",".join(str(self.workdir/e["name"]) for e in plan["files"])
        host=obj.get("HostConfig",{})
        if (obj.get("Image") != image_id or obj.get("Config",{}).get("Image") != image
                or (original and obj.get("Id") != plan["container_id"]) or obj.get("Mounts")
                or host.get("Privileged") or host.get("NetworkMode")=="host"
                or host.get("PidMode")=="host" or host.get("IpcMode")=="host" or host.get("CapAdd")
                or labels.get("com.docker.compose.project")!=PROJECT
                or labels.get("com.docker.compose.service")!="frontend"
                or labels.get("com.docker.compose.project.working_dir")!=str(self.workdir)
                or labels.get("com.docker.compose.project.config_files")!=paths):
            raise Refused("Running service does not match enrolled stateless Compose scope")

    def healthy(self, plan, image, image_id, original=False):
        obj=self.inspect()
        self.verify_identity(obj,plan,image,image_id,original)
        state=obj.get("State",{})
        return bool(state.get("Running") and state.get("Health",{}).get("Status")=="healthy")

    def wait_healthy(self, plan, image, image_id):
        deadline=time.monotonic()+self.health_timeout
        while time.monotonic()<deadline:
            try:
                if self.healthy(plan,image,image_id):
                    return
            except Refused:
                pass
            self.sleep(2)
        raise Refused("Frontend failed its health check")

    def siblings(self):
        # Keep every other running or stopped container identity unchanged.
        # This includes the independent cache project and database.
        rows=self.call([DOCKER,"ps","-a","--no-trunc","--format","{{.ID}}|{{.Names}}"]).splitlines()
        result={}
        for line in rows:
            value,sep,name=line.partition("|")
            if not sep or not HEX.fullmatch(value) or not name:
                raise Refused("Container inventory unavailable")
            if name!=TARGET:
                result[name]=value
        return result

    def replace(self, plan):
        self.call(self.compose(plan)+["up","-d","--no-deps","--no-build","--pull","never","--force-recreate","frontend"],120)

    def apply(self, token, job):
        if not HEX.fullmatch(token) or not JOB.fullmatch(job):
            raise Refused("Invalid plan or job identity")
        trusted_dirs(self.state/"lock")
        lockfd=os.open(self.state/"frontend-update.lock",os.O_CREAT|os.O_NOFOLLOW|os.O_RDWR,0o600)
        try:
            st=os.fstat(lockfd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_nlink!=1 or st.st_mode&0o077:
                raise Refused("Invalid update lock")
            fcntl.flock(lockfd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            return self.execute(token,job)
        finally:
            os.close(lockfd)

    def execute(self, token, job):
        status=self.status()
        if not status["supported"] or status["plan_sha"] != token:
            raise Refused("Reviewed update unavailable, changed or previously used")
        plan,token2=self.plan()
        if token2!=token:
            raise Refused("Reviewed plan changed")
        record={"job":job,"plan_sha":token,"previous":plan["previous"],"candidate":plan["candidate"],
                "previous_image":plan["image_id"],"previous_container":plan["container_id"],
                "files":plan["files"],"env_sha":plan["env_sha"],"config_sha":plan["config_sha"]}
        changed=False
        temp=self.state/("frontend-candidate-"+job+".yml")
        backup=self.state/("frontend-rollback-"+job+".yml")
        try:
            self.stage(record,"preflight")
            old=read(self.override)
            old_config=self.config(plan)
            if (sha(canonical(old_config))!=plan["config_sha"]
                    or old_config["services"]["frontend"].get("image")!=plan["previous"]
                    or self.inspected_image(plan["previous"])!=plan["image_id"]
                    or not self.healthy(plan,plan["previous"],plan["image_id"],original=True)):
                raise Refused("Existing service no longer matches approved healthy baseline")
            before=self.siblings()
            atomic(temp,override_bytes(plan["candidate"]))
            candidate_config=self.config(plan,temp)
            expected=json.loads(canonical(old_config))
            expected["services"]["frontend"]["image"]=plan["candidate"]
            if canonical(candidate_config)!=canonical(expected):
                raise Refused("Candidate changes more than the reviewed Frontend image")
            self.stage(record,"protecting")
            atomic(backup,old)
            record["backup"]=str(backup)
            rollback_tag="xcache-rollback/frontend:"+job
            self.call([DOCKER,"image","tag",plan["image_id"],rollback_tag])
            record["rollback_tag"]=rollback_tag
            self.stage(record,"pulling")
            self.call([DOCKER,"pull",plan["candidate"]],300)
            candidate_id=self.inspected_image(plan["candidate"])
            if candidate_id==plan["image_id"]:
                raise Refused("Candidate resolves to the current image")
            record["candidate_image"]=candidate_id
            # Recheck both the approved files and exact running service after
            # the download. External Compose changes cause a refusal.
            _,recheck=self.plan()
            if (recheck!=token or sha(canonical(self.config(plan)))!=plan["config_sha"]
                    or not self.healthy(plan,plan["previous"],plan["image_id"],original=True)
                    or self.siblings()!=before):
                raise Refused("Change detected before update")
            self.stage(record,"replacing")
            changed=True  # durable recovery record precedes any file mutation
            atomic(self.override,override_bytes(plan["candidate"]))
            if canonical(self.config(plan))!=canonical(expected):
                raise Refused("Effective Compose changed; rolling back")
            self.replace(plan)
            self.stage(record,"verifying")
            self.wait_healthy(plan,plan["candidate"],candidate_id)
            if self.siblings()!=before or canonical(self.config(plan))!=canonical(expected):
                raise Refused("Post-update scope or configuration changed")
            self.stage(record,"completed")
            return 0
        except Exception:
            if not changed:
                self.stage(record,"failed_before_change")
                return 1
            try:
                self.stage(record,"rolling_back")
                old=read(backup,private=True)
                if old!=override_bytes(plan["previous"]):
                    raise Refused("Rollback record changed")
                # Do not overwrite a file independently changed by another root operator.
                if read(self.override) not in (old,override_bytes(plan["candidate"])):
                    raise Refused("Unknown override; manual recovery required")
                # An unrelated external replacement is not ours to overwrite.
                result=self.runner((DOCKER,"container","inspect",TARGET),15)
                if not result.returncode:
                    values=json.loads(result.stdout)
                    if len(values)!=1 or values[0].get("Image") not in (plan["image_id"],record.get("candidate_image")):
                        raise Refused("Unexpected Frontend image; manual recovery required")
                    ref=plan["previous"] if values[0]["Image"]==plan["image_id"] else plan["candidate"]
                    self.verify_identity(values[0],plan,ref,values[0]["Image"])
                atomic(self.override,old)
                for entry in plan["files"]:
                    if sha(read(self.workdir/entry["name"]))!=entry["sha256"]:
                        raise Refused("Reviewed Compose files changed during recovery")
                if sha(read(self.workdir/".env",private=True))!=plan["env_sha"]:
                    raise Refused("Reviewed environment changed during recovery")
                if (sha(canonical(self.config(plan)))!=plan["config_sha"]
                        or self.inspected_image(plan["previous"])!=plan["image_id"]):
                    raise Refused("Reviewed restore baseline no longer exists")
                self.replace(plan)
                self.wait_healthy(plan,plan["previous"],plan["image_id"])
                if self.siblings()!=before:
                    raise Refused("Unexpected other service change")
                self.stage(record,"rolled_back")
            except Exception:
                self.stage(record,"recovery_required")
            return 1
        finally:
            temp.unlink(missing_ok=True)


def main():
    if os.geteuid()!=0:
        raise SystemExit("Root-reviewed update worker required")
    parser=argparse.ArgumentParser()
    parser.add_argument("--status",action="store_true")
    parser.add_argument("--apply",nargs=2,metavar=("PLAN_SHA","JOB_ID"))
    args=parser.parse_args()
    if args.status==bool(args.apply):
        parser.error("Choose status or apply")
    worker=Worker()
    if args.status:
        print(json.dumps(worker.status(),separators=(",",":")))
        return 0
    try:
        return worker.apply(*args.apply)
    except Exception:
        return 1


if __name__=="__main__":
    raise SystemExit(main())
