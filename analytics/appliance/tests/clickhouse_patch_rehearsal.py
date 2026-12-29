#!/usr/bin/env python3
"""Historical official patch-pair rehearsal ONLY. Never an appliance updater.

Runs solely on fresh disposable GitHub runners. The matching live installation
already runs the candidate endpoint of this historical pair; this test cannot
authorize an upgrade there. No production credentials, custom images, paths,
host mounts, deployments or release publication are accepted.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import urllib.request
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parents[3]
REPO="clickhouse/clickhouse-server"
OLD_VERSION="25.8.12.129"
NEW_VERSION="25.8.33.6"
LIVE_REF_DIGEST="sha256:0152dd511befe6a2c2ef53e930726179669b08116da78500b37c51c96ff5ee77"
DIGEST=re.compile(r"sha256:[a-f0-9]{64}\Z")
PROJECT="xcache-ch-patch-ci"
DB=PROJECT+"-clickhouse-1"
COLLECTOR=PROJECT+"-collector-1"
ORIGINAL=PROJECT+"_db_original"
CANDIDATE=PROJECT+"_db_candidate"
RECOVERY=PROJECT+"_db_recovery"
COLLECTOR_STATE=PROJECT+"_collector_state"
NETWORK=PROJECT+"_data"
VERSION=re.compile(r"([0-9]+)\.([0-9]+)\.([0-9]+)\.([0-9]+)\Z")


def run(*args,check=True,timeout=240):
    p=subprocess.run(tuple(map(str,args)),stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding="utf-8",timeout=timeout)
    if check and p.returncode:
        # All files, network and credentials belong only to the fixture.
        raise RuntimeError(f"{args[0]} {args[1]} exited {p.returncode}: {p.stderr[-1800:]}")
    return p


def docker(*args,**kw): return run("docker",*args,**kw)
def inspected(name): return json.loads(docker("inspect",name).stdout)[0]
def version_tuple(v):
    if not isinstance(v,str) or not VERSION.fullmatch(v):raise RuntimeError("Unexpected version")
    return tuple(map(int,v.split(".")))


def proof_release(version):
    url="https://api.github.com/repos/ClickHouse/ClickHouse/releases/tags/v"+version+"-lts"
    req=urllib.request.Request(url,headers={"Accept":"application/vnd.github+json","User-Agent":"XCache-official-patch-rehearsal"})
    with urllib.request.urlopen(req,timeout=30) as f:
        release=json.load(f)
    if release.get("tag_name")!="v"+version+"-lts" or release.get("draft") is not False or release.get("prerelease") is not False:
        raise RuntimeError("Exact official full-version LTS release not found")
    return {"tag_name":release["tag_name"],"published_at":release["published_at"],"html_url":release["html_url"]}


def official_max_patch():
    # Upstream source tag list; no local production network or mutable image
    # channel pull. A new future tag must be separately reviewed, never installed.
    result=run("git","ls-remote","--tags","https://github.com/ClickHouse/ClickHouse.git","refs/tags/v25.8.*-lts",timeout=120)
    versions=[]
    for line in result.stdout.splitlines():
        m=re.fullmatch(r"[a-f0-9]{40}\s+refs/tags/v(25\.8\.[0-9]+\.[0-9]+)-lts",line)
        if m:versions.append(m.group(1))
    if not versions:raise RuntimeError("Official 25.8 source release list unavailable")
    return max(versions,key=version_tuple)


def pin(version):
    release=proof_release(version)
    # Full numeric publisher release only, resolved once to immutable OCI
    # digest BEFORE any fixture container creation; all execution uses digest.
    tagged=REPO+":"+version
    output=docker("pull",tagged,timeout=420).stdout
    match=re.search(r"^Digest: (sha256:[a-f0-9]{64})$",output,re.MULTILINE)
    if not match:raise RuntimeError("Official registry digest not resolved")
    ref=REPO+"@"+match.group(1)
    docker("pull",ref,timeout=420)
    image=json.loads(docker("image","inspect",ref).stdout)[0]
    if ref not in image.get("RepoDigests",[]) or not DIGEST.fullmatch(image.get("Id","")):
        raise RuntimeError("Pinned image identity does not match official registry digest")
    if image.get("Architecture")!="amd64" or image.get("Os")!="linux":
        raise RuntimeError("Wrong platform")
    return {**release,"version":version,"reference":ref,"image_id":image["Id"]}


def query(sql):
    p=docker("exec",DB,"/bin/sh","-ec",
             'exec clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --database analytics --query "$1"',"fixture",sql,timeout=120)
    return p.stdout.strip()


def fingerprint(db="analytics"):
    # Fixed database identifier only; including every row + table schema.
    if db not in ("analytics","recovery"):raise ValueError("fixed fixture database")
    tables=("traffic","alert_settings","alert_state","alert_history")
    data={}
    for table in tables:
        rows=query(f"SELECT * FROM {db}.{table} FINAL ORDER BY ALL FORMAT JSONEachRow" if table!="alert_history" else
                   f"SELECT * FROM {db}.{table} ORDER BY ALL FORMAT JSONEachRow")
        data[table]=hashlib.sha256(rows.encode()).hexdigest()
    schema=query(f"SELECT name, engine, sorting_key, partition_key, primary_key FROM system.tables WHERE database='{db}' ORDER BY name FORMAT JSONEachRow")
    columns=query(f"SELECT table,name,type,position,default_kind,default_expression FROM system.columns WHERE database='{db}' ORDER BY table,position FORMAT JSONEachRow")
    return {"rows":data,"tables":hashlib.sha256(schema.encode()).hexdigest(),"columns":hashlib.sha256(columns.encode()).hexdigest()}


def wait_events(count):
    for _ in range(90):
        p=docker("exec",DB,"/bin/sh","-ec",
                 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --database analytics --query "SELECT count(),uniqExact(event_id) FROM traffic FINAL"',check=False)
        if p.returncode==0 and p.stdout.strip()==f"{count}\t{count}":return
        time.sleep(2)
    raise AssertionError(f"Expected exactly {count} distinct Collector events")


def append_log(path,index):
    stamp=datetime.now(timezone.utc).strftime("%d/%b/%Y:%H:%M:%S +0000")
    with path.open("a") as out:
        out.write(f'[steam] 192.0.2.10 / - - - [{stamp}] "GET /depot/{index} HTTP/1.1" 206 {index} "-" "fixture" "HIT" "cache.steamcontent.com" "-"\n')


def check_config(name,files,volume,expected_image=None):
    item=inspected(name)
    if expected_image and (item["Image"]!=expected_image["image_id"] or item["Config"]["Image"]!=expected_image["reference"]):
        raise AssertionError("Wrong running image")
    mounts={m["Destination"]:m for m in item["Mounts"]}
    target=mounts["/var/lib/clickhouse"]
    if target["Name"]!=volume or not target["RW"] or target["Type"]!="volume":raise AssertionError("Wrong database volume")
    for destination,path,digest in files:
        m=mounts[destination]
        if m["Source"]!=str(path) or m["RW"] or m["Type"]!="bind" or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise AssertionError("Configuration changed")
    if list(item["NetworkSettings"]["Networks"])!=[NETWORK]:
        raise AssertionError("Unexpected DB network")
    if any((item.get("HostConfig",{}).get("PortBindings") or {}).values()):
        raise AssertionError("Database port exposed")


def mounted_users(volume):
    return docker("ps","-q","--filter","volume="+volume).stdout.split()


def clone(old,source,destination):
    # Source is offline, mounted read-only and unchanged. Clone has its own
    # named volume. The old server image NEVER receives new-format storage.
    if source==destination or mounted_users(source) or mounted_users(destination):
        raise RuntimeError("Volume must be offline and separate")
    for v in (source,destination):
        record=json.loads(docker("volume","inspect",v).stdout)[0]
        if record["Name"]!=v or record["Driver"]!="local" or record.get("Labels",{}).get("com.xcache.fixture")!="clickhouse-patch-ci":
            raise RuntimeError("Unexpected or non-fixture volume")
    docker("run","--rm","--network","none","--entrypoint","/bin/bash","--read-only",
           "--user","0:0","--mount",f"type=volume,source={source},target=/source,readonly",
           "--mount",f"type=volume,source={destination},target=/destination",
           old["reference"],"-ec",'test -z "$(ls -A /destination)"; cp -a /source/. /destination/; sync',timeout=300)
    # Byte-for-byte independently sampled archive digest, ownership, permissions,
    # links and names; no source mutation. The test corpus is intentionally small.
    def archive_digest(v):
        return docker("run","--rm","--network","none","--entrypoint","/bin/bash","--read-only",
                      "--user","0:0","--mount",f"type=volume,source={v},target=/source,readonly",
                      old["reference"],"-ec","set -o pipefail; tar --sort=name -cf - -C /source . | sha256sum").stdout.split()[0]
    if archive_digest(source)!=archive_digest(destination):
        raise AssertionError("Offline physical snapshot mismatch")


def main():
    if os.environ.get("GITHUB_ACTIONS")!="true" or os.environ.get("GITHUB_REPOSITORY")!="babakghafouri/Xcache" or os.geteuid()!=0:
        raise RuntimeError("Only disposable root project GitHub runner")
    if version_tuple(OLD_VERSION)[:2]!=version_tuple(NEW_VERSION)[:2] or version_tuple(NEW_VERSION)<=version_tuple(OLD_VERSION):
        raise RuntimeError("Not a forward same-line patch transition")
    for name in (DB,COLLECTOR):
        if docker("inspect",name,check=False).returncode==0:raise RuntimeError("Existing fixture container")
    for name in (ORIGINAL,CANDIDATE,RECOVERY,COLLECTOR_STATE):
        if docker("volume","inspect",name,check=False).returncode==0:raise RuntimeError("Existing volume")
    if docker("network","inspect",NETWORK,check=False).returncode==0:raise RuntimeError("Existing network")
    old=pin(OLD_VERSION);new=pin(NEW_VERSION)
    if old["reference"]==new["reference"] or old["image_id"]==new["image_id"]:raise RuntimeError("Images not distinct")
    maximum=official_max_patch()
    print("OFFICIAL_RELEASE_EVIDENCE "+json.dumps({"historical_previous":old,"historical_candidate":new,
          "upstream_max_25_8_tag":maximum,"live_reported_digest_match":new["reference"].endswith("@"+LIVE_REF_DIGEST)},sort_keys=True),flush=True)
    with tempfile.TemporaryDirectory(prefix="xcache-ch-patch-fixture-") as directory:
        root=Path(directory);root.chmod(0o755)
        init=root/"init.sql";init.write_bytes((ROOT/"analytics/clickhouse/init.sql").read_bytes());init.chmod(0o644)
        cfg=root/"backup.xml"
        cfg.write_text("<clickhouse><storage_configuration><disks><backups><type>local</type><path>/var/lib/clickhouse/backups/</path></backups></disks></storage_configuration><backups><allowed_disk>backups</allowed_disk></backups></clickhouse>")
        cfg.chmod(0o644)
        geo=root/"geoip";geo.mkdir(mode=0o755);logs=root/"logs";logs.mkdir(mode=0o755);access=logs/"access.log";access.touch(mode=0o644)
        files=[("/docker-entrypoint-initdb.d/01-init.sql",init,hashlib.sha256(init.read_bytes()).hexdigest()),
               ("/etc/clickhouse-server/config.d/backup.xml",cfg,hashlib.sha256(cfg.read_bytes()).hexdigest())]
        compose=root/"compose.json";override=root/"override.json"
        # Test-only credential; not read from host or user environment.
        password="fixture-only-xcache-ch-patch"
        services={
            "clickhouse":{"image":old["reference"],"restart":"no","environment":{"CLICKHOUSE_DB":"analytics","CLICKHOUSE_USER":"analytics","CLICKHOUSE_PASSWORD":password,"CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT":"1"},
                          "volumes":["database:/var/lib/clickhouse",str(init)+":/docker-entrypoint-initdb.d/01-init.sql:ro",str(cfg)+":/etc/clickhouse-server/config.d/backup.xml:ro"],
                          "networks":["data"],"healthcheck":{"test":["CMD-SHELL",'clickhouse-client --user "$$CLICKHOUSE_USER" --password "$$CLICKHOUSE_PASSWORD" --query "EXISTS TABLE analytics.traffic" | grep -qx 1'],"interval":"3s","timeout":"3s","retries":30}},
            "collector":{"build":{"context":str(ROOT/"analytics"),"dockerfile":"collector/Dockerfile"},"restart":"no","environment":{"CH_HOST":"clickhouse","CH_USER":"analytics","CH_PASSWORD":password,"CH_DATABASE":"analytics","LOG_PATH":"/var/log/lancache/access.log","GEOIP_DIR":"/geoip","START_AT_END":"false","BATCH_SIZE":"1","FLUSH_SECONDS":"0.5","STORE_QUERY_STRING":"false"},
                         "volumes":[str(logs)+":/var/log/lancache:ro",str(geo)+":/geoip:ro","collector-state:/state"],
                         "networks":["data"],"depends_on":{"clickhouse":{"condition":"service_healthy"}},"stop_grace_period":"30s",
                         "healthcheck":{"test":["CMD","python","-m","collector.health"],"interval":"3s","timeout":"3s","retries":30,"start_period":"10s"}}
        }
        compose.write_text(json.dumps({"services":services,"networks":{"data":{"internal":True,"name":NETWORK}},"volumes":{"database":{"external":True,"name":ORIGINAL},"collector-state":{"external":True,"name":COLLECTOR_STATE}}}))
        def config(image,volume):
            override.write_text(json.dumps({"services":{"clickhouse":{"image":image["reference"]}},"volumes":{"database":{"name":volume}}}))
        def dc(*args,**kw):return docker("compose","--project-name",PROJECT,"-f",compose,"-f",override,*args,**kw)
        def start(image,volume):
            config(image,volume)
            dc("up","-d","--wait","--no-deps","--no-build","--pull","never","--force-recreate","clickhouse",timeout=180)
            check_config(DB,files,volume,image)
            if query("SELECT version()")!=image["version"]:raise AssertionError("Server-reported version mismatch")
        try:
            for volume in (ORIGINAL,CANDIDATE,RECOVERY,COLLECTOR_STATE):
                docker("volume","create","--label","com.xcache.fixture=clickhouse-patch-ci",volume)
            config(old,ORIGINAL);dc("up","-d","--wait","--build",timeout=420)
            check_config(DB,files,ORIGINAL,old)
            if query("SELECT version()")!=OLD_VERSION:raise AssertionError("Wrong old exact server version")
            collector=inspected(COLLECTOR)["Id"]
            collector_mounts=sorted(inspected(COLLECTOR)["Mounts"],key=lambda m:m["Destination"])
            for i in range(1,4):append_log(access,i)
            wait_events(3)
            query("INSERT INTO analytics.alert_settings VALUES ('fixture', 5.0, 1, now64(3))")
            query("INSERT INTO analytics.alert_state VALUES ('fixture','new','warning','fixture','fixture','fixture',5,9,1,now64(3))")
            query("INSERT INTO analytics.alert_history VALUES (generateUUIDv4(),'fixture','new','new','warning','fixture','fixture','fixture',5,9,now64(3))")
            dc("stop","-t","30","collector")
            if inspected(COLLECTOR)["State"]["Running"]:raise AssertionError("Collector still running")
            baseline=fingerprint()
            query("BACKUP DATABASE analytics TO Disk('backups','before-patch')")
            dc("stop","-t","60","clickhouse")
            if inspected(DB)["State"]["Running"] or inspected(DB)["State"]["ExitCode"]!=0:raise AssertionError("Old ClickHouse not cleanly stopped")
            clone(old,ORIGINAL,CANDIDATE);clone(old,ORIGINAL,RECOVERY)
            # Candidate reads only its separately cloned volume; verify real
            # old-to-new state, not synthetic label-only image replacement.
            start(new,CANDIDATE)
            if fingerprint()!=baseline:raise AssertionError("Candidate table data or schema changed")
            if mounted_users(ORIGINAL):raise AssertionError("Original unexpectedly mounted")
            append_log(access,4) # Simulate logging continuing while analytics is halted.
            dc("stop","-t","60","clickhouse")
            # Deliberately rehearse failure before writers resume: exact old
            # image and untouched full old-format backup, never candidate volume.
            start(old,RECOVERY)
            if fingerprint()!=baseline:raise AssertionError("Full offline backup cannot be restored by original version")
            query("RESTORE DATABASE analytics AS recovery FROM Disk('backups','before-patch')")
            if fingerprint("recovery")!=baseline:raise AssertionError("Native database backup restoration differs")
            dc("stop","-t","60","clickhouse")
            # Actual rollback switches to untouched original volume.
            start(old,ORIGINAL)
            if fingerprint()!=baseline:raise AssertionError("Old original data/config changed")
            observed_collector=inspected(COLLECTOR)
            if observed_collector["Id"]!=collector:
                raise AssertionError("Collector container identity unexpectedly changed")
            if sorted(observed_collector["Mounts"],key=lambda m:m["Destination"])!=collector_mounts:
                print("Fixture collector mount diagnostic",json.dumps({"before":collector_mounts,"after":observed_collector["Mounts"]}),flush=True)
                raise AssertionError("Collector persistent mount identity unexpectedly changed")
            dc("start","collector")
            wait_events(4)
            print("HISTORICAL_PATCH_REHEARSAL: native BACKUP/RESTORE, full offline clone, actual forward vendor patch boot, exact row/schema/config verification, pre-write rollback to original image and untouched original volume, real Collector resumed without duplicate/lost event verified.",flush=True)
            print("Historical pair ends at deployed baseline; NOT an approved production update or new catalog.",flush=True)
        finally:
            # Only fresh fixture project and exact fixture volumes.
            dc("down",check=False)
            for volume in (ORIGINAL,CANDIDATE,RECOVERY,COLLECTOR_STATE):
                docker("volume","rm",volume,check=False)


if __name__=="__main__":main()
