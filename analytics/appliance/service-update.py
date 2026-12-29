#!/usr/bin/env python3
"""Once-enrolled signed service update worker; fixed legacy Cache/Collector scopes.
No browser-provided image, command, destination, credentials, or Compose path.
ClickHouse is excluded: database migration and backup restoration are separate.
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

import base64
import ipaddress
import secrets

DOCKER="/usr/bin/docker"
STATE=Path("/var/lib/xcache-ops")
POLICY=Path("/etc/xcache/service-update-policy.json")
KEY=Path("/etc/xcache/service-update-public.pem")
CATALOG=STATE/"service-update-catalog.json"
HEX=re.compile(r"[a-f0-9]{64}\Z")
JOB=re.compile(r"[a-f0-9]{32}\Z")
IMAGE_ID=re.compile(r"sha256:[a-f0-9]{64}\Z")
VERSION=re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,47}\Z")
TERMINAL={"completed","rolled_back","failed_before_change","recovery_required"}
PRODUCT_OVERRIDE="docker-compose.product-update.yml"
PRODUCT_REPOS={"backend":"ghcr.io/babakghafouri/xcache-backend","frontend":"ghcr.io/babakghafouri/xcache-frontend"}
SCOPES={
 "cache":{"project":"lancache","service":"monolithic","container":"lancache",
          "workdir":"/opt/lancache","network":"lancache_default","repo":"lancachenet/monolithic","override":"docker-compose.cache-update.yml",
          "files":{"docker-compose.yml","docker-compose.cache-update.yml"},
          "contract":"cache-layout-v1",
          "mounts":{"/data/cache":("bind",True),"/data/cachedomains":("bind",True),
              "/data/logs":("bind",True),"/var/www":("volume",True),
              "/hooks/entrypoint-pre.d/12_worker_tuning.sh":("bind",False),
              "/hooks/entrypoint-pre.d/13_os_repo_metadata_cache.sh":("bind",False)}},
 "collector":{"project":"lancache-analytics","service":"collector","container":"lancache-analytics-collector-1",
          "workdir":"/opt/xcache-analytics/analytics","network":"lancache-analytics_data","repo":"ghcr.io/babakghafouri/xcache-collector",
          "override":"docker-compose.collector-update.yml",
          "files":{"docker-compose.yml","docker-compose.override.yml","docker-compose.operations.yml",
                   "docker-compose.frontend-update.yml","docker-compose.product-update.yml","docker-compose.collector-update.yml"},
          "contract":"collector-state-db-backward-compatible-v1",
          "mounts":{"/geoip":("bind",False),"/var/log/lancache":("bind",False),"/state":("volume",True)}}}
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



def unique(pairs):
    out={}
    for k,v in pairs:
        if k in out: raise Refused("Duplicate catalog field")
        out[k]=v
    return out


def decode(raw):
    return json.loads(raw,object_pairs_hook=unique)


def pinned(ref,scope):
    return isinstance(ref,str) and re.fullmatch(re.escape(scope["repo"])+r"@sha256:[a-f0-9]{64}",ref) is not None


def override_bytes(scope,ref):
    if not pinned(ref,scope): raise Refused("Unreviewed repository or mutable reference")
    return ("services:\n  "+scope["service"]+":\n    image: "+ref+"\n").encode()


def validate_manifest(raw,now,scopes=SCOPES):
    m=decode(raw)
    if (not isinstance(m,dict) or set(m)!={"schema","issued_at","expires_at","services"}
            or type(m["schema"]) is not int or m["schema"]!=1
            or type(m["issued_at"]) is not int or type(m["expires_at"]) is not int
            or not m["issued_at"]<=now<m["expires_at"]<=m["issued_at"]+90*86400
            or not isinstance(m["services"],dict) or not 1<=len(m["services"])<=2
            or not set(m["services"])<=set(scopes)):
        raise Refused("Invalid or expired service catalog")
    for kind,row in m["services"].items():
        scope=scopes[kind]
        if (not isinstance(row,dict) or set(row)!={"version","sequence","previous","candidate","previous_id","candidate_id","compatibility","evidence_sha256"}
                or not isinstance(row["version"],str) or not VERSION.fullmatch(row["version"])
                or type(row["sequence"]) is not int or not 1<=row["sequence"]<=2**31
                or not pinned(row["previous"],scope) or not pinned(row["candidate"],scope)
                or row["previous"]==row["candidate"]
                or any(not isinstance(row[k],str) or not IMAGE_ID.fullmatch(row[k]) for k in ("previous_id","candidate_id"))
                or row["previous_id"]==row["candidate_id"]
                or row["compatibility"]!=scope["contract"]
                or not isinstance(row["evidence_sha256"],str) or not HEX.fullmatch(row["evidence_sha256"])):
            raise Refused("Unreviewed signed release transition")
    return m


def normalized_config(obj,service=None):
    value=decode(canonical(obj))
    targets=value.get("services",{})
    if not isinstance(targets,dict): raise Refused("Invalid Compose scope")
    # Other service image identities may advance through their separate
    # official worker. No other effective configuration change is ignored.
    for name,row in targets.items():
        if isinstance(row,dict) and "image" in row:
            row["image"]="<reviewed-image>"
    return sha(canonical(value))


def normalize_guard(obj):
    if not isinstance(obj,dict) or not isinstance(obj.get("nftables"),list): raise Refused("Guard table unavailable")
    items=[]; chains={}; rules=set()
    def clean(x):
        if isinstance(x,list):return [clean(y) for y in x]
        if isinstance(x,dict):return {k:clean(v) for k,v in x.items() if k not in ("handle","packets","bytes")}
        return x
    for item in obj["nftables"]:
        if not isinstance(item,dict) or "metainfo" in item:continue
        row=item.get("chain")
        if isinstance(row,dict):chains[row.get("name")]=(row.get("hook"),row.get("prio"))
        if isinstance(item.get("rule"),dict):rules.add(item["rule"].get("chain"))
        items.append(clean(item))
    if chains.get("output")!=("output",-5) or chains.get("prerouting")!=("prerouting",-110) or not {"output","prerouting"}<=rules:
        raise Refused("Expected legacy guard hooks missing")
    return sha(canonical(items))


def validate_product_peer(raw,repos=PRODUCT_REPOS):
    pattern=(r"services:\n  backend:\n    image: ("+re.escape(repos["backend"])+r"@sha256:[a-f0-9]{64})\n"
             r"  frontend:\n    image: ("+re.escape(repos["frontend"])+r"@sha256:[a-f0-9]{64})\n")
    try:text=raw.decode("ascii")
    except UnicodeError:raise Refused("Unreviewed product peer override") from None
    matched=re.fullmatch(pattern,text)
    if not matched:raise Refused("Product peer override must contain only pinned web pair images")
    return {"backend":matched[1],"frontend":matched[2]}


def validate_policy(data,scope,kind):
    fields={"files","env_sha","config_sha","initial_ref","initial_id","sequence","mount_uuid","guard_unit_sha","guard_rules_sha","guard_config_sha","canary"}
    if not isinstance(data,dict) or set(data)!=fields: raise Refused("Incomplete service enrollment")
    for f in ("config_sha","guard_unit_sha","guard_rules_sha","guard_config_sha"):
        if not isinstance(data[f],str) or not HEX.fullmatch(data[f]):raise Refused("Invalid reviewed checksum")
    if data["env_sha"] is not None and (not isinstance(data["env_sha"],str) or not HEX.fullmatch(data["env_sha"])):raise Refused("Invalid environment checksum")
    if (not pinned(data["initial_ref"],scope) or not isinstance(data["initial_id"],str) or not IMAGE_ID.fullmatch(data["initial_id"])
            or type(data["sequence"]) is not int or not 0<=data["sequence"]<2**31
            or not isinstance(data["mount_uuid"],str) or not re.fullmatch(r"[a-f0-9-]{36}",data["mount_uuid"])):
        raise Refused("Invalid enrollment identity")
    files=data["files"]
    if not isinstance(files,list) or not 2<=len(files)<=len(scope["files"]):raise Refused("Invalid Compose enrollment")
    names=[]
    for row in files:
        if not isinstance(row,dict) or set(row)!={"name","sha256"} or row["name"] not in scope["files"]:raise Refused("Invalid Compose file")
        if row["name"]==scope["override"] or (kind=="collector" and row["name"]==PRODUCT_OVERRIDE and row["sha256"] is None):
            if row["sha256"] is not None:raise Refused("Managed override is reviewed separately")
        elif not isinstance(row["sha256"],str) or not HEX.fullmatch(row["sha256"]):raise Refused("Unreviewed Compose file")
        names.append(row["name"])
    if names[0]!="docker-compose.yml" or names[-1]!=scope["override"] or len(set(names))!=len(names):raise Refused("Exact enrolled Compose order required")
    if kind=="collector" and PRODUCT_OVERRIDE in names and (names[-2]!=PRODUCT_OVERRIDE or files[-2]["sha256"] is not None):raise Refused("Product peer must be explicitly enrolled immediately before Collector override")
    if kind=="cache":
        c=data["canary"]
        if (not isinstance(c,dict) or set(c)!={"address","host","path","sha256"}
                or c["host"] not in ("archive.debian.org","archive.ubuntu.com")
                or not isinstance(c["path"],str) or not re.fullmatch(r"/[A-Za-z0-9._/-]{1,240}",c["path"])
                or ".." in c["path"].split("/") or not isinstance(c["sha256"],str) or not HEX.fullmatch(c["sha256"])):
            raise Refused("Known cache continuity canary required")
        try:
            ip=ipaddress.IPv4Address(c["address"])
            if ip.is_unspecified or ip.is_multicast or ip.is_link_local:raise ValueError()
        except ValueError:raise Refused("Invalid reviewed cache listener") from None
    elif data["canary"] is not None:raise Refused("Collector does not use HTTP canary")
    return data


class Worker:
    def __init__(self,state=STATE,policy=POLICY,key=KEY,catalog=CATALOG,scopes=SCOPES,runner=run,now=time.time,sleep=time.sleep,health_timeout=180,
                 guard_path=Path("/etc/systemd/system/xcache-sni-loop-guard.service"),guard_config=Path("/etc/xcache-sni-loop-guard.nft"),peer_repos=PRODUCT_REPOS):
        self.state,self.policy_path,self.key,self.catalog=map(Path,(state,policy,key,catalog))
        self.scopes,self.runner,self.now,self.sleep=scopes,runner,now,sleep
        self.health_timeout=health_timeout;self.guard_path=Path(guard_path);self.guard_config=Path(guard_config);self.peer_repos=peer_repos

    def call(self,argv,timeout=15):
        result=self.runner(tuple(map(str,argv)),timeout)
        if result.returncode or len(result.stdout)>2*1024*1024:raise Refused("Fixed service operation failed")
        return result.stdout.strip()

    def marker(self,k):return self.state/("service-update-"+k+".json")
    def record(self,k):
        try:r=decode(read(self.marker(k),32768,private=True))
        except FileNotFoundError:return None
        if not isinstance(r,dict) or not JOB.fullmatch(r.get("job","")) or r.get("kind")!=k or r.get("phase") not in TERMINAL|{"preflight","protecting","pulling","replacing","verifying","rolling_back"}:
            raise Refused("Invalid durable service record")
        return r

    def stage(self,k,r,phase):
        r.update(phase=phase,updated_at=int(self.now()))
        atomic(self.marker(k),canonical(r))

    def policy(self):
        raw=read(self.policy_path,65536,private=True)
        p=decode(raw)
        if (not isinstance(p,dict) or set(p)!={"schema","profile","publisher_key_sha","services"}
                or type(p["schema"]) is not int or p["schema"]!=1 or p["profile"]!="legacy"
                or not isinstance(p["publisher_key_sha"],str) or not HEX.fullmatch(p["publisher_key_sha"])
                or not isinstance(p["services"],dict) or not p["services"] or not set(p["services"])<=set(self.scopes)):
            raise Refused("Once-reviewed local service enrollment required")
        if sha(read(self.key,8192))!=p["publisher_key_sha"]:raise Refused("Trusted publisher key changed")
        for k,data in p["services"].items():validate_policy(data,self.scopes[k],k)
        return p,sha(raw)

    def signed_catalog(self):
        data=decode(read(self.catalog,16384,private=True))
        if not isinstance(data,dict) or set(data)!={"manifest","signature"}:raise Refused("Catalog unavailable")
        raw=base64.b64decode(data["manifest"],validate=True);sig=base64.b64decode(data["signature"],validate=True)
        if not 1<=len(raw)<=4096 or len(sig)!=64:raise Refused("Invalid signed catalog")
        check=self.call(("/usr/bin/openssl","pkey","-pubin","-in",self.key,"-text","-noout"),5)
        if not check.startswith("ED25519 Public-Key:"):raise Refused("Ed25519 publisher key required")
        with tempfile.TemporaryDirectory(prefix="xcache-service-review-") as directory:
            a=Path(directory)/"manifest";b=Path(directory)/"signature"
            a.write_bytes(raw);b.write_bytes(sig)
            self.call(("/usr/bin/openssl","pkeyutl","-verify","-pubin","-inkey",self.key,"-rawin","-in",a,"-sigfile",b),5)
        return validate_manifest(raw,self.now(),self.scopes),sha(raw)

    def inspect(self,scope):
        values=decode(self.call((DOCKER,"container","inspect",scope["container"])))
        if not isinstance(values,list) or len(values)!=1:raise Refused("Service identity unavailable")
        return values[0]

    def image(self,scope,ref):
        obj=decode(self.call((DOCKER,"image","inspect",ref)))
        if len(obj)!=1 or not IMAGE_ID.fullmatch(obj[0].get("Id","")):raise Refused("Pinned image unavailable")
        if ref not in (obj[0].get("RepoDigests") or []):raise Refused("Registry digest not verified locally")
        # No new implicit volumes outside the explicitly reviewed destinations.
        if set(obj[0].get("Config",{}).get("Volumes") or {})-set(scope["mounts"]):raise Refused("Unexpected implicit volume")
        return obj[0]["Id"]

    def current(self,k,p):
        r=self.record(k)
        if r and r["phase"] not in TERMINAL-{"recovery_required"}:raise Refused("Independent recovery review required")
        if r and r["phase"]=="completed":return r["candidate"],r["candidate_id"],r["sequence"]
        if r:return r["previous"],r["previous_id"],r["sequence"] if r["phase"]=="rolled_back" else r["previous_sequence"]
        return p["initial_ref"],p["initial_id"],p["sequence"]

    def file_check(self,k,p,ref):
        scope=self.scopes[k];work=Path(scope["workdir"])
        for entry in p["files"]:
            path=work/entry["name"]
            if entry["name"]==scope["override"]:
                if read(path)!=override_bytes(scope,ref):raise Refused("Managed image override changed")
            elif k=="collector" and entry["name"]==PRODUCT_OVERRIDE and entry["sha256"] is None:
                self.verify_product_peer(p,validate_product_peer(read(path),self.peer_repos))
            elif sha(read(path))!=entry["sha256"]:raise Refused("Reviewed Compose file changed")
        env=work/".env"
        if p["env_sha"] is None:
            if os.path.lexists(env):raise Refused("Unexpected environment file")
        elif sha(read(env,private=True))!=p["env_sha"]:raise Refused("Reviewed environment changed")

    def verify_product_peer(self,p,refs):
        # Both signed web containers are managed by the other fixed worker.
        # A manually modified peer file must never be treated as an enrolled
        # running pair or silently applied by a Collector update.
        scope=self.scopes["collector"]
        paths=",".join(str(Path(scope["workdir"])/e["name"]) for e in p["files"])
        for kind,ref in refs.items():
            obj=decode(self.call((DOCKER,"container","inspect","lancache-analytics-"+kind+"-1")))
            image=decode(self.call((DOCKER,"image","inspect",ref)))
            if len(obj)!=1 or len(image)!=1:raise Refused("Product peer identity unavailable")
            row=obj[0];labels=row.get("Config",{}).get("Labels") or {}
            if (row.get("Config",{}).get("Image")!=ref or row.get("Image")!=image[0].get("Id")
                    or ref not in (image[0].get("RepoDigests") or []) or not row.get("State",{}).get("Running")
                    or row.get("State",{}).get("Health",{}).get("Status")!="healthy"
                    or labels.get("com.docker.compose.project")!=scope["project"]
                    or labels.get("com.docker.compose.service")!=kind
                    or labels.get("com.docker.compose.project.working_dir")!=scope["workdir"]
                    or labels.get("com.docker.compose.project.config_files")!=paths):
                raise Refused("Managed product peer does not match running healthy signed pair")

    def compose(self,k,p,last=None):
        scope=self.scopes[k];work=Path(scope["workdir"])
        args=[DOCKER,"compose","--project-directory",str(work),"--project-name",scope["project"]]
        if p["env_sha"] is not None:args+=["--env-file",str(work/".env")]
        for entry in p["files"]:
            path=last if last is not None and entry["name"]==scope["override"] else work/entry["name"]
            args+=["-f",str(path)]
        return args

    def config(self,k,p,last=None):
        scope=self.scopes[k];obj=decode(self.call(self.compose(k,p,last)+["config","--format","json"],30))
        service=obj.get("services",{}).get(scope["service"],{});health=service.get("healthcheck",{})
        if (obj.get("name")!=scope["project"] or not service or service.get("privileged") or service.get("network_mode")=="host"
                or service.get("pid")=="host" or service.get("ipc")=="host" or service.get("cap_add")
                or not isinstance(health,dict) or health.get("disable") or (health and not health.get("test"))):
            raise Refused("Only reviewed bridge, health-checked service may update")
        if k=="collector" and any(row["name"]==PRODUCT_OVERRIDE and row["sha256"] is None for row in p["files"]):
            peer=validate_product_peer(read(Path(scope["workdir"])/PRODUCT_OVERRIDE),self.peer_repos)
            if any(obj.get("services",{}).get(name,{}).get("image")!=ref for name,ref in peer.items()):raise Refused("Effective product peer override differs")
        return obj

    def verify_identity(self,k,p,obj,ref,image_id,health=False):
        scope=self.scopes[k];host=obj.get("HostConfig",{});labels=obj.get("Config",{}).get("Labels") or {}
        paths=",".join(str(Path(scope["workdir"])/e["name"]) for e in p["files"])
        mnts={m.get("Destination"):(m.get("Type"),m.get("RW")) for m in obj.get("Mounts",[])}
        if (obj.get("Image")!=image_id or obj.get("Config",{}).get("Image")!=ref or mnts!=scope["mounts"]
                or len(mnts)!=len(obj.get("Mounts",[])) or host.get("Privileged") or host.get("NetworkMode")=="host"
                or host.get("PidMode")=="host" or host.get("IpcMode")=="host" or host.get("CapAdd")
                or labels.get("com.docker.compose.project")!=scope["project"]
                or labels.get("com.docker.compose.service")!=scope["service"]
                or labels.get("com.docker.compose.project.working_dir")!=scope["workdir"]
                or labels.get("com.docker.compose.project.config_files")!=paths):
            raise Refused("Running service is not the exact enrolled Compose scope")
        networks=obj.get("NetworkSettings",{}).get("Networks") or {}
        if set(networks)!={scope["network"]} or host.get("NetworkMode")!=scope["network"]:
            raise Refused("Reviewed bridge network required")
        ports=host.get("PortBindings") or {}
        if k=="cache":
            if set(ports)!={"80/tcp","443/tcp"} or any(
                    not isinstance(ports[port],list) or not ports[port] or
                    any(binding.get("HostPort")!=port.split("/")[0] or binding.get("HostIp") not in ("","0.0.0.0",p["canary"]["address"]) for binding in ports[port])
                    for port in ports):
                raise Refused("Reviewed cache port bindings required")
        elif ports:raise Refused("Collector must not publish host ports")
        if health and not (obj.get("State",{}).get("Running") and obj.get("State",{}).get("Health",{}).get("Status")=="healthy"):
            raise Refused("Service is not healthy")
        return obj

    def layout(self,obj):
        host=obj["HostConfig"]
        mounts=[{k:m.get(k) for k in ("Type","Source","Destination","RW","Name","Driver","Propagation")} for m in obj["Mounts"]]
        nets={name:row.get("NetworkID") for name,row in obj["NetworkSettings"]["Networks"].items()}
        return canonical({"mounts":sorted(mounts,key=lambda x:x["Destination"]),"networks":nets,
            "network_mode":host.get("NetworkMode"),"ports":host.get("PortBindings"),
            "restart":host.get("RestartPolicy"),"security":host.get("SecurityOpt"),"cap_drop":host.get("CapDrop")})

    def siblings(self,k):
        rows=self.call((DOCKER,"ps","-a","--no-trunc","--format","{{.ID}}|{{.Names}}")).splitlines();result={}
        for line in rows:
            value,sep,name=line.partition("|")
            if not sep or not HEX.fullmatch(value) or not name:raise Refused("Container inventory unavailable")
            if name!=self.scopes[k]["container"]:result[name]=value
        return result

    def guard(self,p):
        if sha(read(self.guard_path))!=p["guard_unit_sha"] or sha(read(self.guard_config))!=p["guard_config_sha"]:raise Refused("Reviewed guard source changed")
        for args,value in [(("is-active",),"active"),(("is-enabled",),"enabled")]:
            if self.call(("/usr/bin/systemctl",*args,"xcache-sni-loop-guard.service"),3)!=value:raise Refused("Guard is not active and enabled")
        if "docker.service" not in self.call(("/usr/bin/systemctl","show","xcache-sni-loop-guard.service","-p","Before","--value"),3).split():
            raise Refused("Guard is not ordered before Docker")
        rules=decode(self.call(("/usr/sbin/nft","-j","list","table","inet","xcache_sni_guard"),5))
        if normalize_guard(rules)!=p["guard_rules_sha"]:raise Refused("Reviewed live guard rules changed")
        if self.call(("/usr/bin/findmnt","-rn","-o","FSTYPE,UUID","--mountpoint","/mnt/lancache"),3).split()!=["xfs",p["mount_uuid"]]:
            raise Refused("Reviewed cache object mount changed")

    def canary(self,k,p,job):
        if k!="cache":return
        c=p["canary"];host=c["host"];addr=c["address"];path=c["path"]
        self.call((DOCKER,"exec",self.scopes[k]["container"],"nginx","-t"),15)
        with tempfile.TemporaryDirectory(prefix="xcache-continuity-") as directory:
            dest=Path(directory)/"payload";ua="XCache-Service-Update-"+job+"-"+secrets.token_hex(4)
            status=self.call(("/usr/bin/curl","--noproxy","*","-fsS","--max-time","12","--max-filesize","65536",
                   "--resolve",host+":80:"+addr,"--range","0-32767","-A",ua,"-o",dest,"-w","%{http_code}","http://"+host+path),15)
            if status not in ("200","206") or dest.stat().st_size>65536 or sha(dest.read_bytes())!=c["sha256"]:raise Refused("Previously cached continuity object changed")
            log=Path("/mnt/lancache/logs/access.log")
            fd=os.open(log,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            try:
                st=os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):raise Refused("Cache access log unavailable")
                for _ in range(5):
                    os.lseek(fd,max(0,os.fstat(fd).st_size-4*1024*1024),os.SEEK_SET)
                    block=os.read(fd,4*1024*1024)
                    if any(ua.encode() in line and b'"HIT"' in line for line in block.splitlines()):
                        # Require a genuine TLS handshake/certificate through the unchanged SNI listener.
                        self.call((DOCKER,"exec",self.scopes[k]["container"],"curl","--noproxy","*","-sS","-I","--max-time","10","--resolve","dl.google.com:443:127.0.0.1","-o","/dev/null","https://dl.google.com/"),12)
                        return
                    self.sleep(1)
            finally:os.close(fd)
            raise Refused("Cached object did not produce an observed HIT")

    def database_schema(self,k):
        if k!="collector":return None
        # Fixed, metadata-only query; existing container authentication stays
        # inside ClickHouse and no subscriber rows or secret values leave it.
        command='clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --database analytics --query "SELECT name, create_table_query FROM system.tables WHERE database = \'analytics\' ORDER BY name FORMAT JSONEachRow"'
        result=self.call((DOCKER,"exec","lancache-analytics-clickhouse-1","/bin/sh","-ec",command),15)
        tables=[decode(line) for line in result.splitlines()]
        if not any(t.get("name")=="traffic" for t in tables):raise Refused("Expected analytics schema unavailable")
        return sha(canonical(tables))

    def plan(self,k):
        policy,psha=self.policy()
        if k not in policy["services"]:raise Refused("Service has not been enrolled")
        p=policy["services"][k];m,catsha=self.signed_catalog()
        if k not in m["services"]:raise Refused("No signed release for this service")
        row=m["services"][k];ref,image_id,seq=self.current(k,p)
        if row["previous"]!=ref or row["previous_id"]!=image_id or row["sequence"]<=seq:
            raise Refused("Signed transition does not match installed release or is already consumed")
        self.file_check(k,p,ref)
        obj=self.verify_identity(k,p,self.inspect(self.scopes[k]),ref,image_id,health=True)
        token=sha(canonical({"policy":psha,"catalog":catsha,"kind":k,"container":obj["Id"],"sequence":seq}))
        return p,row,seq,obj,token

    def status(self):
        rows={};busy=False;recovery=False
        for k in self.scopes:
            try:
                r=self.record(k)
                if r:
                    busy|=r["phase"] not in TERMINAL
                    recovery|=r["phase"]=="recovery_required"
            except Exception:
                r=None;recovery=True
            row={"supported":False,"plan_sha":None,"version":None,"job":({"id":r["job"],"phase":r["phase"]} if r else None),
                 "reason":"Signed release or once-reviewed enrollment not available"}
            try:
                _,release,_,_,token=self.plan(k)
                row.update(supported=True,plan_sha=token,version=release["version"],reason="Signed compatible release available; service continuity will be revalidated")
            except Exception:pass
            rows[k]=row
        return {"services":rows,"busy":busy,"recovery_required":recovery}

    def replace(self,k,p):
        self.call(self.compose(k,p)+["up","-d","--no-deps","--no-build","--pull","never","--force-recreate",self.scopes[k]["service"]],180)

    def wait(self,k,p,ref,image,layout):
        end=time.monotonic()+self.health_timeout
        while time.monotonic()<end:
            try:
                o=self.verify_identity(k,p,self.inspect(self.scopes[k]),ref,image,health=True)
                if self.layout(o)==layout:return
            except Exception:pass
            self.sleep(2)
        raise Refused("Service health or mount/network layout failed validation")

    def apply(self,k,token,job):
        if k not in self.scopes or not HEX.fullmatch(token) or not JOB.fullmatch(job):raise Refused("Invalid service request")
        trusted_dirs(self.state/"lock")
        fd=os.open(self.state/"maintenance.lock",os.O_CREAT|os.O_NOFOLLOW|os.O_RDWR,0o600)
        try:
            st=os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_nlink!=1 or st.st_mode&0o077:raise Refused("Invalid update lock")
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            return self.execute(k,token,job)
        finally:os.close(fd)

    def execute(self,k,token,job):
        status=self.status()
        if status["busy"] or status["recovery_required"] or status["services"][k]["plan_sha"]!=token:
            raise Refused("Reviewed service plan changed or unavailable")
        p,row,seq,obj,current_token=self.plan(k)
        if token!=current_token:raise Refused("Reviewed plan changed")
        scope=self.scopes[k];override=Path(scope["workdir"])/scope["override"]
        r={"kind":k,"job":job,"sequence":row["sequence"],"previous_sequence":seq,"previous":row["previous"],"candidate":row["candidate"],
           "previous_id":row["previous_id"],"candidate_id":row["candidate_id"],"plan_sha":token}
        changed=False;before=self.siblings(k);layout=self.layout(obj);schema=None
        backup=self.state/("service-rollback-"+job+".yml");temp=self.state/("service-candidate-"+job+".yml")
        old_config=None;expected=None
        try:
            self.stage(k,r,"preflight")
            self.guard(p);self.canary(k,p,job);schema=self.database_schema(k)
            old_config=self.config(k,p)
            if (normalized_config(old_config)!=p["config_sha"] or old_config["services"][scope["service"]].get("image")!=row["previous"]
                    or self.image(scope,row["previous"])!=row["previous_id"]):raise Refused("Reviewed Compose baseline changed")
            expected=decode(canonical(old_config));expected["services"][scope["service"]]["image"]=row["candidate"]
            atomic(temp,override_bytes(scope,row["candidate"]))
            if canonical(self.config(k,p,temp))!=canonical(expected):raise Refused("Candidate alters more than the service image")
            self.stage(k,r,"protecting");atomic(backup,read(override));r["backup"]=str(backup)
            rollback_tag="xcache-rollback/"+k+":"+job;self.call((DOCKER,"image","tag",row["previous_id"],rollback_tag));r["rollback_tag"]=rollback_tag
            self.stage(k,r,"pulling")
            self.call((DOCKER,"pull",row["candidate"]),300)
            if self.image(scope,row["candidate"])!=row["candidate_id"]:raise Refused("Signed candidate image identity differs")
            self.file_check(k,p,row["previous"]);self.guard(p)
            live=self.verify_identity(k,p,self.inspect(scope),row["previous"],row["previous_id"],health=True)
            if live["Id"]!=obj["Id"] or self.layout(live)!=layout or self.siblings(k)!=before or canonical(self.config(k,p))!=canonical(old_config) or self.database_schema(k)!=schema:
                raise Refused("Service changed before replacement")
            self.stage(k,r,"replacing");changed=True
            atomic(override,override_bytes(scope,row["candidate"]))
            if canonical(self.config(k,p))!=canonical(expected):raise Refused("Effective Compose changed")
            self.replace(k,p);self.stage(k,r,"verifying")
            self.wait(k,p,row["candidate"],row["candidate_id"],layout)
            self.guard(p);self.canary(k,p,job);self.file_check(k,p,row["candidate"])
            if self.siblings(k)!=before or canonical(self.config(k,p))!=canonical(expected) or self.database_schema(k)!=schema:raise Refused("Post-update service scope or analytics schema changed")
            self.stage(k,r,"completed");return 0
        except Exception:
            if not changed:self.stage(k,r,"failed_before_change");return 1
            try:
                self.stage(k,r,"rolling_back")
                old=read(backup,private=True)
                if self.siblings(k)!=before or self.database_schema(k)!=schema:raise Refused("Unrelated service or schema changed; independent recovery required")
                if old!=override_bytes(scope,row["previous"]) or read(override) not in (old,override_bytes(scope,row["candidate"])):
                    raise Refused("Unexpected override; independent recovery required")
                result=self.runner((DOCKER,"container","inspect",scope["container"]),15)
                if not result.returncode:
                    values=decode(result.stdout)
                    if len(values)!=1 or values[0].get("Image") not in (row["previous_id"],row["candidate_id"]):raise Refused("Unexpected replacement")
                    ref=row["previous"] if values[0]["Image"]==row["previous_id"] else row["candidate"]
                    self.verify_identity(k,p,values[0],ref,values[0]["Image"])
                atomic(override,old);self.file_check(k,p,row["previous"])
                if canonical(self.config(k,p))!=canonical(old_config) or self.image(scope,row["previous"])!=row["previous_id"]:
                    raise Refused("Previous release or configuration unavailable")
                self.guard(p);self.replace(k,p);self.wait(k,p,row["previous"],row["previous_id"],layout)
                self.guard(p);self.canary(k,p,job);self.file_check(k,p,row["previous"])
                if self.siblings(k)!=before or self.database_schema(k)!=schema:raise Refused("Unexpected unrelated service or schema change")
                self.stage(k,r,"rolled_back")
            except Exception:self.stage(k,r,"recovery_required")
            return 1
        finally:temp.unlink(missing_ok=True)


def main():
    if os.geteuid()!=0:raise SystemExit("Reviewed host worker requires root")
    parser=argparse.ArgumentParser()
    parser.add_argument("--status",action="store_true")
    parser.add_argument("--apply",nargs=3,metavar=("SERVICE","PLAN_SHA","JOB_ID"))
    args=parser.parse_args()
    if args.status==bool(args.apply):parser.error("Choose status or apply")
    worker=Worker()
    if args.status:
        print(json.dumps(worker.status(),separators=(",",":")));return 0
    try:return worker.apply(*args.apply)
    except Exception:return 1


if __name__=="__main__":raise SystemExit(main())
