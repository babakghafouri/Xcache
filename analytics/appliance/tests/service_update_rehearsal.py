#!/usr/bin/env python3
"""Real disposable Docker rehearsals; never run on an installed appliance.

Derive distinct OCI digests from the actual pinned cache image and actual
Collector source. A valid candidate differs by a fixture label only; a bad
one fails health. This exercises the complete service worker + registry
digest transition, not compatibility of an unpublished real version pair.
"""
import argparse
import base64
import fcntl
import hashlib
import re
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import tempfile

ROOT=Path(__file__).resolve().parents[3]
FIX=Path("/var/lib/xcache-service-ci")
# Hosted runner /opt can be owned/writable by its setup user; retain the
# exact production trusted-parent check by injecting root-only fixture paths.
BASE=FIX/"lancache"
ANALYTICS=FIX/"analytics"
MOUNT=Path("/mnt/lancache")
UNIT=Path("/etc/systemd/system/xcache-sni-loop-guard.service")
RULES=Path("/etc/xcache-sni-loop-guard.nft")
REG="127.0.0.1:5007"
REG_CONTAINER="xcache-service-ci-registry"
PIN="lancachenet/monolithic@sha256:d51b8de81f4476d91554f975f1d4816b33c1510283c800131b3a2dd9fe0e1529"

def load(name,path):
    loader=importlib.machinery.SourceFileLoader(name,str(path));spec=importlib.util.spec_from_loader(name,loader)
    m=importlib.util.module_from_spec(spec);loader.exec_module(m);return m
w=load("service_worker",ROOT/"analytics/appliance/service-update.py")
product=load("product_worker",ROOT/"analytics/appliance/product-update.py")
protocol=load("release_protocol",ROOT/"analytics/common/release_protocol.py")
b=load("bridge_fixture",ROOT/"appliance/tests/bridge_smoke.py")

def run(*args,check=True,timeout=180):
    p=subprocess.run(tuple(map(str,args)),stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False,text=True,timeout=timeout)
    if check and p.returncode:
        # Fixture only; no private data. Never print real production config.
        raise RuntimeError(f"Fixture command {args[0]} {args[1:3]} failed: {p.stderr[-2000:]}")
    return p

def private(path,raw):
    path.write_bytes(raw if isinstance(raw,bytes) else raw.encode());path.chmod(0o600)

def docker(*args,**kw):return run("docker",*args,**kw)
def inspected(name):return json.loads(docker("inspect",name).stdout)[0]
def dimage(ref):return json.loads(docker("image","inspect",ref).stdout)[0]

def candidate_images(kind,base,health):
    repo=REG+"/xcache-"+kind
    result=[]
    build=FIX/"build";build.mkdir(exist_ok=True)
    for label in ("old","new","bad"):
        tag=repo+":"+label
        path=build/("Dockerfile."+kind)
        body=f"FROM {base}\nLABEL io.xcache.fixture-version={label}\n"
        if label=="bad":
            body+="HEALTHCHECK --interval=2s --timeout=2s --retries=1 CMD exit 1\n"
            if kind=="collector":body+='CMD ["python","-c","raise SystemExit(1)"]\n'
        elif health:body+=health+"\n"
        path.write_text(body)
        docker("build","-f",path,"-t",tag,build,timeout=360)
        docker("push",tag,timeout=300)
        refs=[r for r in dimage(tag).get("RepoDigests",[]) if r.startswith(repo+"@sha256:")]
        assert len(refs)==1, "Fixture registry digest unavailable"
        ref=refs[0];docker("pull",ref,timeout=180)
        result.append((ref,dimage(ref)["Id"]))
    assert len({ref for ref,_ in result})==3 and len({i for _,i in result})==3
    return repo,result


def compose(work,project,files,*args,check=True,timeout=240):
    cmd=["compose","--project-directory",str(work),"--project-name",project,"--env-file",str(work/".env")]
    for f in files:cmd+=["-f",str(work/f)]
    return docker(*cmd,*args,check=check,timeout=timeout)

def wait_count(expected):
    for _ in range(90):
        p=docker("exec","lancache-analytics-clickhouse-1","/bin/sh","-ec",
                 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --database analytics --query "SELECT count(),uniqExact(event_id) FROM traffic FINAL"',check=False)
        if p.returncode==0 and p.stdout.strip()==f"{expected}\t{expected}":return
        time.sleep(2)
    raise AssertionError(f"Collector did not reach exactly {expected} unique events")

def append_log(path,index):
    from datetime import datetime,timezone
    t=datetime.now(timezone.utc).strftime("%d/%b/%Y:%H:%M:%S +0000")
    with path.open("a") as f:f.write(f'[steam] 192.0.2.10 / - - - [{t}] "GET /depot/{index} HTTP/1.1" 206 {index} "-" "fixture" "HIT" "cache.steamcontent.com" "-"\n')


class CacheWorker(w.Worker):
    def canary(self,kind,p,job):
        # Real HTTP cache/published TLS listener from the independent namespace.
        # Certificate is synthetic and trusted only for this fixture.
        if kind!="cache":return super().canary(kind,p,job)
        before=len(b.cache_records(MOUNT/"logs/access.log",2))
        b.request("archive.ubuntu.com",80,"/xcache-ci.bin")
        assert b.cache_records(MOUNT/"logs/access.log",before+1)[-1]=="HIT"
        b.request("fixture.tls.example",443,"/xcache-ci.bin",cert=FIX/"cert.pem")


def actual_pair(args,kind):
    if args.actual_kind!=kind:return None
    repo=w.SCOPES[kind]["repo"]
    images=[]
    for digest in (args.previous_digest,args.candidate_digest):
        ref=repo+"@"+digest
        docker("pull",ref,timeout=360)
        image=dimage(ref)
        if ref not in (image.get("RepoDigests") or []):raise RuntimeError("Actual registry digest not verified")
        images.append((ref,image["Id"]))
    if images[0]==images[1] or images[0][1]==images[1][1]:raise RuntimeError("Distinct real images required")
    # Explicit reverse transition exercises the actual destination→source
    # pair over the same cache and Collector state, without an invented tag.
    return repo,images+[images[0]]


def arguments():
    parser=argparse.ArgumentParser()
    parser.add_argument("--actual-kind",choices=("cache","collector"))
    parser.add_argument("--previous-digest")
    parser.add_argument("--candidate-digest")
    parser.add_argument("--release-version")
    parser.add_argument("--sequence",type=int)
    parser.add_argument("--evidence-out",type=Path)
    args=parser.parse_args()
    if args.actual_kind:
        if (os.environ.get("GITHUB_EVENT_NAME")!="workflow_dispatch" or os.environ.get("GITHUB_REF")!="refs/heads/main"
                or os.environ.get("GITHUB_REPOSITORY")!="babakghafouri/Xcache"
                or not re.fullmatch(r"[a-f0-9]{40}",os.environ.get("GITHUB_SHA",""))
                or not os.environ.get("GITHUB_RUN_ID","").isdigit() or not os.environ.get("GITHUB_RUN_ATTEMPT","").isdigit()
                or not all(isinstance(d,str) and w.IMAGE_ID.fullmatch(d) for d in (args.previous_digest,args.candidate_digest))
                or args.previous_digest==args.candidate_digest or not args.release_version or not w.VERSION.fullmatch(args.release_version)
                or type(args.sequence) is not int or not 1<=args.sequence<2**31 or args.evidence_out is None):
            parser.error("Actual pair evidence requires a main/manual exact digest pair and immutable workflow identity")
        if run("git","-c","safe.directory="+str(ROOT),"-C",ROOT,"rev-parse","HEAD").stdout.strip()!=os.environ["GITHUB_SHA"]:
            parser.error("Evidence checkout is not the exact workflow SHA")
    elif any(x is not None for x in (args.previous_digest,args.candidate_digest,args.release_version,args.sequence,args.evidence_out)):
        parser.error("Synthetic fixture cannot emit actual candidate evidence")
    return args


def emit_evidence(args,images):
    if not args.actual_kind:return
    checks=["real_registry_digests","forward_update","reverse_update_same_state","unchanged_related_services","unchanged_guard_mount_network","clickhouse_same_version_backup_restore"]
    if args.actual_kind=="cache":checks+=["miss_hit","persistent_hit","tls_passthrough"]
    if args.actual_kind=="collector":checks+=["persistent_spool_cursor","new_events_without_duplicates","unchanged_analytics_schema"]
    raw={"schema":1,"rehearsal":"real-published-digest-pair","kind":args.actual_kind,
         "commit":os.environ["GITHUB_SHA"],"run_id":int(os.environ["GITHUB_RUN_ID"]),"run_attempt":int(os.environ["GITHUB_RUN_ATTEMPT"]),
         "version":args.release_version,"sequence":args.sequence,"previous":images[0][0],"previous_id":images[0][1],
         "candidate":images[1][0],"candidate_id":images[1][1],"compatibility":w.SCOPES[args.actual_kind]["contract"],"checks":sorted(checks)}
    if args.evidence_out.exists() or args.evidence_out.is_symlink():raise RuntimeError("Evidence output already exists")
    with args.evidence_out.open("xb") as f:f.write(w.canonical(raw))
    args.evidence_out.chmod(0o644)
    print("Actual published digest pair verified; immutable evidence generated without publication.")


def main():
    args=arguments()
    if os.geteuid()!=0 or os.environ.get("GITHUB_ACTIONS")!="true":
        raise RuntimeError("Only disposable root GitHub Actions runner may execute")
    if any(p.exists() or p.is_symlink() for p in (BASE,ANALYTICS,FIX,MOUNT,UNIT,RULES,Path("/opt/lancache"),Path("/opt/xcache-analytics"))):
        raise RuntimeError("Refusing existing installation or fixture")
    for n in ("lancache","lancache-analytics-collector-1","lancache-analytics-clickhouse-1",REG_CONTAINER):
        if docker("container","inspect",n,check=False).returncode==0:raise RuntimeError("Refusing existing container")
    for n in ("lancache_default","lancache-analytics_data"):
        if docker("network","inspect",n,check=False).returncode==0:raise RuntimeError("Refusing existing network")
    if run("nft","list","table","inet","xcache_sni_guard",check=False).returncode==0:raise RuntimeError("Refusing existing guard")
    if b.NS in run("ip","netns","list").stdout:raise RuntimeError("Refusing existing network namespace")
    origin=dns=None;loop=None;cache_files=["docker-compose.yml","docker-compose.cache-update.yml"]
    cross=not args.actual_kind
    collector_files=["docker-compose.yml"]+(["docker-compose.product-update.yml"] if cross else [])+["docker-compose.collector-update.yml"]
    try:
        FIX.mkdir(mode=0o700);(FIX/"state").mkdir(mode=0o700);BASE.mkdir(mode=0o755)
        MOUNT.mkdir(mode=0o755)
        # New disposable backing file only, verify exact loop association before
        # formatting. No system or production device can be a target.
        disk=FIX/"cache-xfs.img";run("truncate","-s","3G",disk)
        loop=run("losetup","--find","--show",disk).stdout.strip()
        assert loop.startswith("/dev/loop") and run("losetup","-n","-O","BACK-FILE",loop).stdout.strip()==str(disk)
        run("mkfs.xfs","-f",loop);run("mount",loop,MOUNT)
        assert run("findmnt","-rn","-o","SOURCE","--mountpoint",MOUNT).stdout.strip()==loop
        uuid=run("findmnt","-rn","-o","UUID","--mountpoint",MOUNT).stdout.strip()
        (MOUNT/"cache").mkdir();(MOUNT/"logs").mkdir();(BASE/"hooks").mkdir()
        shutil.copyfile(ROOT/"appliance/hooks/90_xcache_tuning.sh",BASE/"hooks/90_xcache_tuning.sh");(BASE/"hooks/90_xcache_tuning.sh").chmod(0o755)
        docker("run","-d","--name",REG_CONTAINER,"-p","127.0.0.1:5007:5000","registry:2",timeout=180)
        for _ in range(30):
            if run("curl","-fsS","http://"+REG+"/v2/",check=False).returncode==0:break
            time.sleep(1)
        else:raise RuntimeError("Fixture registry unavailable")
        docker("pull",PIN,timeout=300)
        cache_repo,cache_images=actual_pair(args,"cache") or candidate_images("cache",PIN,"HEALTHCHECK --interval=3s --timeout=3s --retries=5 CMD nginx -t >/dev/null 2>&1 || exit 1")
        # Fixed old/new scope mirrors legacy names and project but only the
        # disposable registry is injected; production CLI has immutable scopes.
        c=w.SCOPES["cache"].copy()
        c.update(repo=cache_repo,workdir=str(BASE),mounts={
          "/data/cache":["bind",True],"/data/logs":["bind",True],"/data/cachedomains":["volume",True],"/var/www":["volume",True],
          "/hooks/entrypoint-pre.d/90_xcache_tuning.sh":["bind",False]})
        c["mounts"]={k:tuple(v) for k,v in c["mounts"].items()}
        scopes={"cache":c,"collector":w.SCOPES["collector"].copy()}
        base=(ROOT/"appliance/compose.yaml").read_text().replace("/opt/lancache/hooks/90_xcache_tuning.sh",str(BASE/"hooks/90_xcache_tuning.sh"))
        # Real stock configuration with fixture-only DNS and explicit unchanged
        # health check. The image is replaced solely by the final override.
        base=base.replace("    env_file: .env","    env_file: .env\n    dns: [192.0.2.1]")
        (BASE/"docker-compose.yml").write_text(base)
        private(BASE/".env",f"CACHE_ROOT={MOUNT}\nCACHE_DISK_SIZE=2g\nCACHE_INDEX_SIZE=500m\nMIN_FREE_DISK=1g\nCACHE_MAX_AGE=1d\nNGINX_WORKER_PROCESSES=2\nXCACHE_WORKER_CONNECTIONS=4096\nXCACHE_THREAD_COUNT=4\nUPSTREAM_DNS=127.0.0.11\nLOGFILE_RETENTION=1\nTZ=UTC\n")
        private(BASE/cache_files[-1],w.override_bytes(c,cache_images[0][0]))
        run("openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN=fixture.tls.example","-addext","subjectAltName=DNS:fixture.tls.example","-keyout",FIX/"key.pem","-out",FIX/"cert.pem")
        run("ip","netns","add",b.NS);run("ip","link","add",b.VETH,"type","veth","peer","name",b.PEER)
        run("ip","link","set",b.PEER,"netns",b.NS);run("ip","addr","add",b.HOST+"/30","dev",b.VETH)
        run("ip","link","set",b.VETH,"up");run("ip","netns","exec",b.NS,"ip","link","set","lo","up")
        run("ip","netns","exec",b.NS,"ip","addr","add",b.ORIGIN+"/30","dev",b.PEER);run("ip","netns","exec",b.NS,"ip","link","set",b.PEER,"up")
        origin=subprocess.Popen(("ip","netns","exec",b.NS,sys.executable,str(ROOT/"appliance/tests/bridge_origin_fixture.py"),str(FIX/"cert.pem"),str(FIX/"key.pem")),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        dns=subprocess.Popen((sys.executable,str(ROOT/"appliance/tests/bridge_origin_fixture.py"),"--dns"),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        time.sleep(1);assert origin.poll() is None and dns.poll() is None
        compose(BASE,"lancache",cache_files,"create")
        bridge="br-"+docker("network","inspect","lancache_default","--format","{{.Id}}").stdout.strip()[:12]
        # Real static legacy guard semantics, unchanged across replacement.
        RULES.write_text(f'''table inet xcache_sni_guard {{
 chain output {{ type filter hook output priority -5; policy accept;
 ip daddr {b.HOST} tcp dport 443 counter reject with tcp reset
 }}
 chain prerouting {{ type filter hook prerouting priority -110; policy accept;
 iifname "{bridge}" ip daddr {b.HOST} tcp dport 443 counter reject with tcp reset
 }}
}}\n''')
        UNIT.write_text("[Unit]\nDescription=Disposable static legacy guard\nBefore=docker.service\n[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/usr/sbin/nft -f "+str(RULES)+"\n[Install]\nWantedBy=multi-user.target\n")
        run("systemctl","daemon-reload");run("systemctl","enable","--now","xcache-sni-loop-guard.service")
        compose(BASE,"lancache",cache_files,"up","-d","--no-deps","--no-build","--pull","never","--force-recreate","--wait","monolithic",timeout=220)
        b.wait_ready()
        b.request("archive.ubuntu.com",80,"/xcache-ci.bin");b.request("archive.ubuntu.com",80,"/xcache-ci.bin")
        assert b.cache_records(MOUNT/"logs/access.log",2)[:2]==["MISS","HIT"]
        b.request("fixture.tls.example",443,"/xcache-ci.bin",cert=FIX/"cert.pem")
        b.request("self.fixture.example",443,"/xcache-ci.bin",cert=FIX/"cert.pem",expected=False)
        # Real Collector source and ClickHouse with disposable persistent volumes.
        ANALYTICS.mkdir(parents=True,mode=0o755)
        logdir=FIX/"collector-logs";logdir.mkdir(mode=0o755)
        # The Collector's runtime uid must traverse fixture log paths inside its
        # bind mount; parent /var/lib/xcache-service-ci never exposed.
        geodir=FIX/"geoip";geodir.mkdir(mode=0o755)
        access=logdir/"access.log";access.touch();access.chmod(0o644)
        docker("build","-f",ROOT/"analytics/collector/Dockerfile","-t","xcache-ci-collector:base",ROOT/"analytics",timeout=480)
        collector_repo,collector_images=actual_pair(args,"collector") or candidate_images("collector","xcache-ci-collector:base",None)
        scopes["collector"]=w.SCOPES["collector"].copy();scopes["collector"]["repo"]=collector_repo;scopes["collector"]["workdir"]=str(ANALYTICS)
        product_repos={kind:REG+"/xcache-"+kind for kind in product.KINDS}
        
        if cross:
            # The web pair uses synthetic pinned health-checked image code; the
            # Collector and ClickHouse here are the real service fixture. Both
            # policies share the actual Compose file order and maintenance lock.
            def web_release(version,commit):
                images={}
                for kind in product.KINDS:
                    build=FIX/("web-"+kind+version);build.mkdir()
                    (build/"Dockerfile").write_text('FROM busybox:1.36\nRUN touch /ready\nCMD ["sleep","86400"]\n')
                    tag=product_repos[kind]+":"+version
                    docker("build","--label","org.opencontainers.image.revision="+commit,
                           "--label","org.opencontainers.image.version="+version,
                           "--label","org.opencontainers.image.source="+protocol.WEB,
                           "--label","org.xcache.schema-fingerprint="+"4"*64,"-t",tag,build,timeout=300)
                    docker("push",tag)
                    ref=next(r for r in dimage(tag)["RepoDigests"] if r.startswith(product_repos[kind]+"@sha256:"))
                    images[kind]={"ref":ref,"id":dimage(ref)["Id"]}
                return {"schema":1,"repository":protocol.REPOSITORY,"version":version,"commit":commit,
                        "published_at":"2026-12-29T12:00:00Z","scope":"legacy-web-v1","images":images,
                        "schema_fingerprint":"4"*64,"tests":{k:i for i,k in enumerate(protocol.WORKFLOWS,1)}}
            web_old=web_release("v1.0.0","1"*40);web_new=web_release("v1.0.1","2"*40)
        init=ANALYTICS/"init.sql";shutil.copyfile(ROOT/"analytics/clickhouse/init.sql",init);init.chmod(0o644)
        backup_cfg=ANALYTICS/"backup.xml"
        backup_cfg.write_text("<clickhouse><storage_configuration><disks><backups><type>local</type><path>/var/lib/clickhouse/backups/</path></backups></disks></storage_configuration><backups><allowed_disk>backups</allowed_disk></backups></clickhouse>")
        private(ANALYTICS/".env","CLICKHOUSE_PASSWORD=fixture-only-not-secret\n")
        data={"name":"lancache-analytics","services":{
            "clickhouse":{"image":"clickhouse/clickhouse-server:25.8","restart":"unless-stopped",
                          "environment":{"CLICKHOUSE_USER":"analytics","CLICKHOUSE_PASSWORD":"${CLICKHOUSE_PASSWORD}","CLICKHOUSE_DB":"analytics","CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT":"1"},
                          "volumes":["database:/var/lib/clickhouse",str(init)+":/docker-entrypoint-initdb.d/01-init.sql:ro",str(backup_cfg)+":/etc/clickhouse-server/config.d/backup.xml:ro"],
                          "networks":["data"],"healthcheck":{"test":["CMD-SHELL",'clickhouse-client --user "$$CLICKHOUSE_USER" --password "$$CLICKHOUSE_PASSWORD" --query "EXISTS TABLE analytics.traffic" | grep -qx 1'],"interval":"3s","timeout":"3s","retries":30}},
            "collector":{"image":collector_images[0][0],"restart":"unless-stopped","init":True,
                         "security_opt":["no-new-privileges:true"],"cap_drop":["ALL"],
                         "environment":{"CH_HOST":"clickhouse","CH_USER":"analytics","CH_PASSWORD":"${CLICKHOUSE_PASSWORD}","CH_DATABASE":"analytics",
                                        "LOG_PATH":"/var/log/lancache/access.log","GEOIP_DIR":"/geoip","START_AT_END":"false","BATCH_SIZE":"1","FLUSH_SECONDS":"0.2"},
                         "volumes":[str(logdir)+":/var/log/lancache:ro",str(geodir)+":/geoip:ro","collector-state:/state"],
                         "networks":["data"],"depends_on":{"clickhouse":{"condition":"service_healthy"}},
                         "healthcheck":{"test":["CMD","python","-m","collector.health"],"interval":"3s","timeout":"3s","retries":30,"start_period":"10s"}}},
            "volumes":{"database":{},"collector-state":{}},"networks":{"data":{"internal":True}}}
        if cross:
            for kind in product.KINDS:
                data["services"][kind]={"image":web_old["images"][kind]["ref"],"restart":"unless-stopped",
                     "networks":["data"],"stop_grace_period":"1s",
                     "healthcheck":{"test":["CMD-SHELL","test -f /ready"],"interval":"1s","timeout":"1s","retries":3}}
        (ANALYTICS/"docker-compose.yml").write_text(json.dumps(data))
        if cross:private(ANALYTICS/"docker-compose.product-update.yml",product.override_bytes(web_old["images"]))
        private(ANALYTICS/collector_files[-1],w.override_bytes(scopes["collector"],collector_images[0][0]))
        docker("pull","clickhouse/clickhouse-server:25.8",timeout=360)
        compose(ANALYTICS,"lancache-analytics",collector_files,"up","-d","--wait",timeout=220)
        append_log(access,1);wait_count(1)
        # One-time fixture enrollment + real local Ed25519 publisher.
        private_key=FIX/"publisher-private";public=FIX/"publisher-public"
        run("openssl","genpkey","-algorithm","ED25519","-out",private_key);run("openssl","pkey","-in",private_key,"-pubout","-out",public)
        policy_path=FIX/"policy.json";catalog=FIX/"state/service-update-catalog.json"
        worker=CacheWorker(state=FIX/"state",policy=policy_path,key=public,catalog=catalog,scopes=scopes,health_timeout=60,peer_repos=product_repos)
        guard_obj=json.loads(run("nft","-j","list","table","inet","xcache_sni_guard").stdout)
        policies={}
        for k,work,files,images in (("cache",BASE,cache_files,cache_images),("collector",ANALYTICS,collector_files,collector_images)):
            p={"files":[{"name":f,"sha256":None if f==files[-1] or (k=="collector" and f=="docker-compose.product-update.yml") else w.sha((work/f).read_bytes())} for f in files],
               "env_sha":w.sha((work/".env").read_bytes()),"config_sha":"a"*64,"initial_ref":images[0][0],"initial_id":images[0][1],
               "sequence":0,"mount_uuid":uuid,"guard_unit_sha":w.sha(UNIT.read_bytes()),"guard_config_sha":w.sha(RULES.read_bytes()),
               "guard_rules_sha":w.normalize_guard(guard_obj),"canary":{"address":b.HOST,"host":"archive.ubuntu.com","path":"/xcache-ci.bin","sha256":w.sha(b.PAYLOAD)} if k=="cache" else None}
            p["config_sha"]=w.normalized_config(worker.config(k,p));policies[k]=p
        private(policy_path,w.canonical({"schema":1,"profile":"legacy","publisher_key_sha":w.sha(public.read_bytes()),"services":policies}))
        if cross:
            # Product channel enrollment uses the same fixed project and peer
            # override order, but a separate signed manifest and root policy.
            product_policy=FIX/"product-channel-policy.json"
            channel_state=FIX/"state/product-channel";channel_state.mkdir(mode=0o700)
            def sign_web(name,release):
                raw=FIX/(name+".json");sig=FIX/(name+".sig")
                private(raw,protocol.canonical(release))
                run("openssl","pkeyutl","-sign","-inkey",private_key,"-rawin","-in",raw,"-out",sig);sig.chmod(0o600)
                return raw.read_bytes(),sig.read_bytes()
            oldraw,oldsig=sign_web("channel-baseline",web_old)
            channel=product.Channel(ANALYTICS,FIX/"state",public,product_policy,protocol=protocol,
                                    repos=product_repos,peer_repo=collector_repo,health_timeout=60)
            current_config=channel.worker.config({"files":[{"name":f} for f in collector_files]})
            private(product_policy,product.canonical({"schema":1,"profile":"reviewed-stable-web-v1",
                "public_sha":product.sha(public.read_bytes()),"baseline_sha":product.sha(oldraw),
                "schema_fingerprint":web_old["schema_fingerprint"],
                "files":[{"name":"docker-compose.yml","sha256":product.sha((ANALYTICS/"docker-compose.yml").read_bytes())},
                         {"name":"docker-compose.collector-update.yml","sha256":None}],
                "env_sha":product.sha((ANALYTICS/".env").read_bytes()),
                "scope_sha":product.Channel.scope_hash(current_config,peer=True),
                "recovery":"LEGACY VM AND SNAPSHOT RECOVERY REHEARSED"}))
            frozen_product_policy=product_policy.read_bytes();frozen_service_policy=policy_path.read_bytes()
        def sign(kind,images,previous,candidate,sequence):
            now=int(time.time())
            row={"version":"fixture-"+str(sequence),"sequence":sequence,"previous":images[previous][0],"previous_id":images[previous][1],
                 "candidate":images[candidate][0],"candidate_id":images[candidate][1],"compatibility":scopes[kind]["contract"],"evidence_sha256":"a"*64}
            manifest=w.canonical({"schema":1,"issued_at":now-1,"expires_at":now+300,"services":{kind:row}})
            raw=FIX/"catalog-raw";signature=FIX/"catalog-sig";private(raw,manifest)
            run("openssl","pkeyutl","-sign","-inkey",private_key,"-rawin","-in",raw,"-out",signature)
            private(catalog,w.canonical({"manifest":base64.b64encode(manifest).decode(),"signature":base64.b64encode(signature.read_bytes()).decode()}))
        for kind,images in (("cache",cache_images),("collector",collector_images)):
            target=scopes[kind]["container"];layout=worker.layout(inspected(target));siblings=worker.siblings(kind)
            sign(kind,images,0,1,1)
            try:worker.plan(kind)
            except Exception:
                observed=inspected(target);print("Fixture planning diagnostic",kind,"mounts",[(m.get("Destination"),m.get("Type"),m.get("RW")) for m in observed.get("Mounts",[])],"network",list(observed.get("NetworkSettings",{}).get("Networks",{})),"health",observed.get("State",{}).get("Health",{}).get("Status"),"ports",observed.get("HostConfig",{}).get("PortBindings"),file=sys.stderr);raise
            approval=worker.status()["services"][kind];assert approval["supported"],approval
            if cross and kind=="collector":
                # Both fixed workers must refuse while the common maintenance
                # lock is owned. No update marker, container or override changes.
                newraw,newsig=sign_web("channel-candidate-test",web_new)
                prepared=channel.review(base64.b64encode(newraw).decode(),base64.b64encode(newsig).decode(),write=True)
                fd=os.open(FIX/"state/maintenance.lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
                try:
                    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    for attempt in (lambda:worker.apply(kind,approval["plan_sha"],"f"*32),
                                    lambda:channel.apply(prepared["plan_sha"],"f"*32)):
                        try:attempt()
                        except BlockingIOError:pass
                        else:raise AssertionError("Concurrent maintenance lock was bypassed")
                    assert worker.siblings(kind)==siblings
                finally:os.close(fd)
            assert worker.apply(kind,approval["plan_sha"],("a" if kind=="cache" else "b")*32)==0
            assert worker.record(kind)["phase"]=="completed" and inspected(target)["Image"]==images[1][1]
            assert worker.layout(inspected(target))==layout and worker.siblings(kind)==siblings
            if kind=="collector":
                append_log(access,2);wait_count(2)
                if cross:
                    # The Collector's signed update changed only its final peer
                    # override. Product has not been re-enrolled. The exact
                    # current peer is verified; both web images replace while
                    # the healthy Collector/cache/ClickHouse identities persist.
                    before_web=channel.worker.siblings()
                    newraw,newsig=sign_web("channel-candidate-test",web_new)
                    prepared=channel.review(base64.b64encode(newraw).decode(),base64.b64encode(newsig).decode(),write=True)
                    assert prepared["supported"],prepared
                    assert channel.apply(prepared["plan_sha"],"e"*32)==0,channel.worker.status()
                    assert channel.worker.status()["job"]["phase"]=="completed"
                    assert channel.worker.siblings()==before_web
                    assert inspected("lancache-analytics-backend-1")["Image"]==web_new["images"]["backend"]["id"]
                    assert inspected("lancache-analytics-frontend-1")["Image"]==web_new["images"]["frontend"]["id"]
                    assert product_policy.read_bytes()==frozen_product_policy and policy_path.read_bytes()==frozen_service_policy
                    assert (ANALYTICS/"docker-compose.collector-update.yml").read_bytes()==w.override_bytes(scopes["collector"],collector_images[1][0])
                    # The subsequent Collector failed-health update must retain
                    # these new peer web IDs and previous Collector state.
                    siblings=worker.siblings(kind)
                    print("Sequential Collector then product update passed: same enrollment, disjoint overrides, unchanged peers.")
            sign(kind,images,1,2,2);approval=worker.status()["services"][kind];assert approval["supported"],approval
            result=worker.apply(kind,approval["plan_sha"],("c" if kind=="cache" else "d")*32)
            if args.actual_kind==kind:
                assert result==0 and worker.record(kind)["phase"]=="completed" and inspected(target)["Image"]==images[0][1],worker.record(kind)
            else:
                assert result==1 and worker.record(kind)["phase"]=="rolled_back" and inspected(target)["Image"]==images[1][1],worker.record(kind)
            assert worker.layout(inspected(target))==layout and worker.siblings(kind)==siblings
            if kind=="collector":append_log(access,3);wait_count(3)
            print(kind+": real signed registry digest update and "+("reverse exact-pair update" if args.actual_kind==kind else "failed-health rollback")+"; continuity and sibling identity verified")
        # Same-version backup/restore only. A ClickHouse image replacement or
        # downgrade is NOT implemented or certified by this test.
        def sql(query):
            return docker("exec","lancache-analytics-clickhouse-1","clickhouse-client","--query",query,timeout=90).stdout.strip()
        # Use the configured fixture account (no real application credentials).
        def query(q):
            return docker("exec","lancache-analytics-clickhouse-1","/bin/sh","-ec",'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --query "$1"',"fixture",q,timeout=90).stdout.strip()
        query("BACKUP TABLE analytics.traffic TO Disk('backups','xcache-ci-backup')")
        query("RESTORE TABLE analytics.traffic AS analytics.restore_fixture FROM Disk('backups','xcache-ci-backup')")
        assert query("SELECT count(),uniqExact(event_id),sum(bytes) FROM analytics.traffic FINAL")==query("SELECT count(),uniqExact(event_id),sum(bytes) FROM analytics.restore_fixture FINAL")
        print("ClickHouse same-version real backup/restore and event integrity verified; upgrade remains disabled")
        emit_evidence(args,cache_images if args.actual_kind=="cache" else collector_images)
    finally:
        if ANALYTICS.exists():compose(ANALYTICS,"lancache-analytics",collector_files,"down","--volumes",check=False)
        if BASE.exists():compose(BASE,"lancache",cache_files,"down","--volumes",check=False)
        for proc in (origin,dns):
            if proc:
                proc.terminate()
                try:proc.wait(timeout=5)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()
        if UNIT.exists():
            run("systemctl","disable","--now","xcache-sni-loop-guard.service",check=False);UNIT.unlink(missing_ok=True)
            run("systemctl","daemon-reload",check=False)
        run("nft","delete","table","inet","xcache_sni_guard",check=False)
        RULES.unlink(missing_ok=True)
        docker("rm","-f",REG_CONTAINER,check=False)
        run("ip","link","del",b.VETH,check=False);run("ip","netns","del",b.NS,check=False)
        if loop:
            run("umount",MOUNT,check=False);run("losetup","-d",loop,check=False)
        for path in (ANALYTICS,BASE,MOUNT,FIX):
            if path.exists():shutil.rmtree(path)


if __name__=="__main__":main()
