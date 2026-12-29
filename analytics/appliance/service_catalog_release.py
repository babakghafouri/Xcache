#!/usr/bin/env python3
"""Verify immutable exact-pair evidence, stage, and explicitly publish a service
catalog to the already-existing latest stable XCache release.

This script is for protected GitHub workflows only. It never contacts a
deployment host, creates an OCI tag, or generates synthetic evidence.
"""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import zipfile

REPO="babakghafouri/Xcache"
PAIR_PATH=".github/workflows/xcache-service-pair-rehearsal.yml"
STAGE_PATH=".github/workflows/xcache-service-catalog-stage.yml"
HEX=re.compile(r"[a-f0-9]{64}\Z")
COMMIT=re.compile(r"[a-f0-9]{40}\Z")
DIGEST=re.compile(r"sha256:[a-f0-9]{64}\Z")
VERSION=re.compile(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")
SERVICE_VERSION=re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,47}\Z")
REPOS={"cache":"lancachenet/monolithic","collector":"ghcr.io/babakghafouri/xcache-collector"}
COMPATIBILITY={"cache":"cache-layout-v1","collector":"collector-state-db-backward-compatible-v1"}
COMMON={"real_registry_digests","forward_update","reverse_update_same_state","unchanged_related_services","unchanged_guard_mount_network","clickhouse_same_version_backup_restore"}
CHECKS={"cache":COMMON|{"miss_hit","persistent_hit","tls_passthrough"},
        "collector":COMMON|{"persistent_spool_cursor","new_events_without_duplicates","unchanged_analytics_schema"}}
CATALOG="xcache-service-updates.json"
SIGNATURE="xcache-service-updates.sig"
RECORD="service-stage-record.json"


class Refused(Exception):pass


def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode()


def unique(pairs):
    out={}
    for k,v in pairs:
        if k in out:raise Refused("Duplicate evidence field")
        out[k]=v
    return out


def decode(raw):return json.loads(raw,object_pairs_hook=unique)
def sha(raw):return hashlib.sha256(raw).hexdigest()


def number(value):
    if not isinstance(value,str) or not re.fullmatch(r"[1-9][0-9]{0,19}",value):raise Refused("Numeric run/artifact ID required")
    return int(value)


def command(argv,limit=2*1024*1024,env=None):
    result=subprocess.run(tuple(map(str,argv)),check=False,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60,env=env)
    if result.returncode or len(result.stdout)>limit:raise Refused("Fixed release verification command failed")
    return result.stdout


def api(path):
    if not isinstance(path,str) or not path.startswith("/"):raise Refused("Invalid fixed API path")
    return decode(command(("gh","api","repos/"+REPO+path)))


def workflow_identity(path):
    result=api("/actions/workflows/"+path.split("/")[-1])
    if result.get("path")!=path or type(result.get("id")) is not int:raise Refused("Unreviewed workflow identity")
    return result["id"]


def workflow_run(run_id,path,commit):
    run=api("/actions/runs/"+str(run_id))
    if (run.get("id")!=run_id or run.get("workflow_id")!=workflow_identity(path) or run.get("path") not in (path,path+"@refs/heads/main")
            or run.get("status")!="completed" or run.get("conclusion")!="success" or run.get("event")!="workflow_dispatch"
            or run.get("head_branch")!="main" or run.get("head_sha")!=commit
            or run.get("repository",{}).get("full_name")!=REPO or run.get("head_repository",{}).get("full_name")!=REPO
            or type(run.get("run_attempt")) is not int or run["run_attempt"]<1):
        raise Refused("Exact successful main/manual workflow evidence required")
    return run


def artifact(run,artifact_id,name,files):
    info=api("/actions/artifacts/"+str(artifact_id))
    source=info.get("workflow_run") or {}
    if (info.get("id")!=artifact_id or info.get("name")!=name or info.get("expired") is not False
            or source.get("id")!=run["id"] or source.get("head_sha")!=run["head_sha"]
            or not isinstance(info.get("digest"),str) or not DIGEST.fullmatch(info["digest"])
            or type(info.get("size_in_bytes")) is not int or not 1<=info["size_in_bytes"]<=1024*1024):
        raise Refused("Immutable evidence artifact identity invalid")
    raw=command(("gh","api","repos/"+REPO+"/actions/artifacts/"+str(artifact_id)+"/zip"),1024*1024)
    if "sha256:"+sha(raw)!=info["digest"]:raise Refused("Evidence artifact checksum differs")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if len(z.infolist())!=len(files) or set(z.namelist())!=set(files):
            raise Refused("Unexpected evidence files")
        out={}
        for item in z.infolist():
            if item.is_dir() or item.file_size>65536:raise Refused("Evidence member too large")
            out[item.filename]=z.read(item)
    return out,info["digest"]


def validate_proof(raw,kind,commit,run_id,attempt):
    p=decode(raw)
    fields={"schema","rehearsal","kind","commit","run_id","run_attempt","version","sequence",
            "previous","candidate","previous_id","candidate_id","compatibility","checks"}
    if (not isinstance(p,dict) or set(p)!=fields or type(p["schema"]) is not int or p["schema"]!=1
            or p["rehearsal"]!="real-published-digest-pair" or p["kind"]!=kind or p["commit"]!=commit
            or type(p["run_id"]) is not int or p["run_id"]!=run_id or type(p["run_attempt"]) is not int or p["run_attempt"]!=attempt
            or not isinstance(p["version"],str) or not SERVICE_VERSION.fullmatch(p["version"])
            or type(p["sequence"]) is not int or not 1<=p["sequence"]<2**31
            or p["compatibility"]!=COMPATIBILITY[kind] or p["checks"]!=sorted(CHECKS[kind])):
        raise Refused("Real exact-pair compatibility evidence incomplete")
    for field in ("previous","candidate"):
        ref=p[field]
        if not isinstance(ref,str) or not ref.startswith(REPOS[kind]+"@") or not DIGEST.fullmatch(ref.split("@",1)[1]):
            raise Refused("Unexpected service publisher or mutable reference")
    for field in ("previous_id","candidate_id"):
        if not isinstance(p[field],str) or not DIGEST.fullmatch(p[field]):raise Refused("Invalid image configuration identity")
    if p["previous"]==p["candidate"] or p["previous_id"]==p["candidate_id"]:raise Refused("Distinct exact pair required")
    row={k:p[k] for k in ("version","sequence","previous","candidate","previous_id","candidate_id","compatibility")}
    row["evidence_sha256"]=sha(raw)
    return row


def evidence(kind,run_id,artifact_id,commit):
    run=workflow_run(run_id,PAIR_PATH,commit)
    name=f"xcache-service-evidence-{kind}-{run_id}-{run['run_attempt']}"
    files,digest=artifact(run,artifact_id,name,["service-evidence.json"])
    row=validate_proof(files["service-evidence.json"],kind,commit,run_id,run["run_attempt"])
    provenance={"kind":kind,"run_id":run_id,"run_attempt":run["run_attempt"],"artifact_id":artifact_id,
                "artifact_digest":digest,"evidence_sha256":row["evidence_sha256"]}
    return row,provenance


def verify_stable(version,commit):
    if not isinstance(version,str) or not VERSION.fullmatch(version):raise Refused("Exact stable product version required")
    release=api("/releases/latest")
    if release.get("tag_name")!=version or release.get("draft") is not False or release.get("prerelease") is not False:
        raise Refused("Existing latest stable product release not found")
    ref=api("/git/ref/tags/"+version).get("object",{})
    if ref.get("type")=="tag" and isinstance(ref.get("sha"),str) and COMMIT.fullmatch(ref["sha"]):
        ref=api("/git/tags/"+ref["sha"]).get("object",{})
    if ref.get("type")!="commit" or ref.get("sha")!=commit:raise Refused("Stable product release commit differs")
    return release


def context():
    commit=os.environ.get("GITHUB_SHA","")
    if (os.environ.get("GITHUB_ACTIONS")!="true" or os.environ.get("GITHUB_REPOSITORY")!=REPO
            or os.environ.get("GITHUB_REF")!="refs/heads/main" or os.environ.get("GITHUB_EVENT_NAME")!="workflow_dispatch"
            or not COMMIT.fullmatch(commit) or command(("git","rev-parse","HEAD")).decode().strip()!=commit
            or api("/git/ref/heads/main").get("object",{}).get("sha")!=commit):
        raise Refused("Exact current main/manual checkout required")
    return commit,number(os.environ.get("GITHUB_RUN_ID","")),number(os.environ.get("GITHUB_RUN_ATTEMPT",""))


def write_new(path,raw):
    with path.open("xb") as f:f.write(raw)


def stage(args):
    commit,run_id,attempt=context()
    verify_stable(args.release,commit)
    rows={};sources=[]
    for kind in REPOS:
        run=getattr(args,kind+"_run")
        art=getattr(args,kind+"_artifact")
        if not run and not art:continue
        row,source=evidence(kind,number(run),number(art),commit)
        rows[kind]=row;sources.append(source)
    if not rows:raise Refused("At least one actual published pair evidence artifact required")
    now=int(time.time());catalog=canonical({"schema":1,"issued_at":now,"expires_at":now+30*86400,"services":rows})
    if len(catalog)>4096:raise Refused("Catalog too large")
    record=canonical({"schema":1,"commit":commit,"release":args.release,"run_id":run_id,"run_attempt":attempt,
                      "catalog_sha256":sha(catalog),"evidence":sources})
    out=args.out;out.mkdir(mode=0o700)
    write_new(out/CATALOG,catalog);write_new(out/RECORD,record)
    print("Exact real-pair evidence verified and unsigned catalog staged; no publication.")


def sign(raw,key_b64,out):
    try:key=base64.b64decode(key_b64,validate=True)
    except ValueError:raise Refused("Protected publisher key unavailable") from None
    if not 1<=len(key)<=8192:raise Refused("Protected publisher key unavailable")
    # Keep private key out of argv, logs, repo, artifacts and subprocess env.
    with tempfile.TemporaryDirectory(prefix="xcache-service-sign-") as directory:
        private=Path(directory)/"key";public=Path(directory)/"pub";manifest=Path(directory)/"manifest"
        fd=os.open(private,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"wb") as stream:stream.write(key)
        manifest.write_bytes(raw)
        env={"PATH":"/usr/bin:/bin","LANG":"C"}
        command(("openssl","pkey","-in",private,"-pubout","-out",public),env=env)
        if not command(("openssl","pkey","-pubin","-in",public,"-text","-noout"),env=env).startswith(b"ED25519 Public-Key:"):
            raise Refused("Ed25519 publisher key required")
        command(("openssl","pkeyutl","-sign","-inkey",private,"-rawin","-in",manifest,"-out",out),env=env)
        if len(out.read_bytes())!=64:raise Refused("Invalid detached signature")
        command(("openssl","pkeyutl","-verify","-pubin","-inkey",public,"-rawin","-in",manifest,"-sigfile",out),env=env)


def verify_environment():
    # Referencing a missing GitHub environment creates an unprotected default;
    # explicitly refuse publication unless independent reviewer rules exist.
    environment=api("/environments/xcache-release")
    rules=environment.get("protection_rules")
    reviewers=[r for r in rules if isinstance(r,dict) and r.get("type")=="required_reviewers"
               and r.get("prevent_self_review") is True
               and isinstance(r.get("reviewers"),list) and r["reviewers"]] if isinstance(rules,list) else []
    if environment.get("name")!="xcache-release" or not reviewers:
        raise Refused("Protected reviewer environment with self-review disabled required")


def publish(args):
    commit,_,_=context()
    verify_environment()
    if args.confirmation!="PUBLISH TESTED XCACHE SERVICE CATALOG":raise Refused("Explicit protected publication confirmation required")
    release=verify_stable(args.release,commit)
    if any(a.get("name") in (CATALOG,SIGNATURE) for a in release.get("assets",[]) if isinstance(a,dict)):
        raise Refused("Service assets already exist; independent review required")
    run_id=number(args.stage_run)
    run=workflow_run(run_id,STAGE_PATH,commit)
    files,_=artifact(run,number(args.stage_artifact),f"xcache-service-catalog-stage-{run_id}-{run['run_attempt']}",[CATALOG,RECORD])
    raw=files[CATALOG];record=decode(files[RECORD]);catalog=decode(raw)
    if (not isinstance(record,dict) or set(record)!={"schema","commit","release","run_id","run_attempt","catalog_sha256","evidence"}
            or record["schema"]!=1 or record["commit"]!=commit or record["release"]!=args.release
            or record["run_id"]!=run_id or record["run_attempt"]!=run["run_attempt"] or record["catalog_sha256"]!=sha(raw)
            or not isinstance(record["evidence"],list) or not 1<=len(record["evidence"])<=2
            or not isinstance(catalog,dict) or set(catalog)!={"schema","issued_at","expires_at","services"}
            or catalog["schema"]!=1 or type(catalog["issued_at"])is not int or type(catalog["expires_at"])is not int
            or not catalog["issued_at"]<=int(time.time())<catalog["expires_at"]<=catalog["issued_at"]+30*86400):
        raise Refused("Staged catalog or immutable receipt invalid")
    rows={}
    for source in record["evidence"]:
        kind=source.get("kind") if isinstance(source,dict) else None
        if kind not in REPOS or kind in rows or type(source.get("run_id"))is not int or type(source.get("artifact_id"))is not int:
            raise Refused("Invalid evidence provenance")
        row,rechecked=evidence(kind,source["run_id"],source["artifact_id"],commit)
        if source!=rechecked:raise Refused("Exact original evidence no longer matches")
        rows[kind]=row
    if catalog["services"]!=rows or canonical(catalog)!=raw:raise Refused("Catalog differs from rechecked actual pair evidence")
    with tempfile.TemporaryDirectory(prefix="xcache-service-publish-") as directory:
        root=Path(directory);manifest=root/CATALOG;signature=root/SIGNATURE
        manifest.write_bytes(raw);sign(raw,os.environ.get("XCACHE_RELEASE_SIGNING_KEY_B64",""),signature)
        # Recheck immutable latest product tag/main immediately before mutation.
        context();verify_environment();release=verify_stable(args.release,commit)
        if any(a.get("name") in (CATALOG,SIGNATURE) for a in release.get("assets",[]) if isinstance(a,dict)):
            raise Refused("Service assets appeared concurrently; no overwrite")
        command(("gh","release","upload",args.release,manifest,signature,"--repo",REPO))
        observed=verify_stable(args.release,commit)
        for path in (manifest,signature):
            assets=[a for a in observed.get("assets",[]) if a.get("name")==path.name]
            if len(assets)!=1 or assets[0].get("state")!="uploaded" or assets[0].get("size")!=path.stat().st_size or assets[0].get("digest")!="sha256:"+sha(path.read_bytes()):
                raise Refused("Publication not verified; independent review required")
        print("Exact tested service catalog and signature attached to verified stable release.")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("stage","publish"))
    parser.add_argument("--release",required=True)
    parser.add_argument("--cache-run",default="")
    parser.add_argument("--cache-artifact",default="")
    parser.add_argument("--collector-run",default="")
    parser.add_argument("--collector-artifact",default="")
    parser.add_argument("--out",type=Path)
    parser.add_argument("--stage-run")
    parser.add_argument("--stage-artifact")
    parser.add_argument("--confirmation")
    args=parser.parse_args()
    try:
        if args.action=="stage":
            if args.out is None:raise Refused("Stage output required")
            stage(args)
        else:publish(args)
    except (Refused,ValueError,TypeError,KeyError,OSError,zipfile.BadZipFile,subprocess.SubprocessError) as e:
        # Fixed Refused messages are safe; never print data, subprocess stderr,
        # artifact content, authorization header or signing key.
        raise SystemExit(str(e) if isinstance(e,Refused) else "Service catalog verification refused")
if __name__=="__main__":main()
