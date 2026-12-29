#!/usr/bin/env python3
"""Stage and explicitly publish tested XCache web release artifacts.

No deployment. Staging never pushes, tags, signs or publishes. Publication
requires the exact successful staging workflow and explicit protected manual
workflow confirmation. Only the two official GHCR service repositories are used.
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from datetime import datetime,timezone

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from common import release_protocol as p

CONFIRM="PUBLISH TESTED XCACHE RELEASE"
STAGE_WORKFLOW=".github/workflows/xcache-release-stage.yml"
ROOT=Path(__file__).resolve().parents[2]


def fail(message):
    raise SystemExit(message)


def command(*args,input_data=None,timeout=600):
    result=subprocess.run(args,cwd=ROOT,check=False,input=input_data,stdout=subprocess.PIPE,
                          stderr=None,timeout=timeout)
    if result.returncode:
        # Never echo credential-bearing command arguments or response bodies.
        fail("Checked command failed: "+args[0])
    return result.stdout


def gh(path,method="GET",fields=None,allow_404=False):
    # All paths are fixed repository-relative API resources generated below.
    args=["gh","api","--method",method,"repos/"+p.REPOSITORY+path]
    for key,value in (fields or {}).items():
        args+=["-F",key+"="+json.dumps(value)] if isinstance(value,(bool,int)) else ["-f",key+"="+value]
    result=subprocess.run(args,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
    if result.returncode:
        if allow_404 and b"HTTP 404" in result.stderr:
            return None
        fail("GitHub release API request failed")
    return json.loads(result.stdout)


def stage_tag(kind,commit):
    return "xcache-release-stage-"+kind+":"+commit


def gates(mode,version,commit):
    if (os.environ.get("GITHUB_ACTIONS")!="true" or os.environ.get("GITHUB_REPOSITORY")!=p.REPOSITORY
            or os.environ.get("GITHUB_REF")!="refs/heads/main" or os.environ.get("GITHUB_EVENT_NAME")!="workflow_dispatch"
            or not p.VERSION.fullmatch(version) or not p.COMMIT.fullmatch(commit)):
        fail("Official release work requires an explicit main-branch workflow dispatch")
    checked=command("git","rev-parse","HEAD").decode().strip()
    if checked!=commit:
        fail("Checkout does not match the reviewed exact commit")
    if os.environ.get("GITHUB_SHA")!=commit:
        fail("Stage and publish the exact current tested main-branch workflow commit")
    if mode=="publish" and os.environ.get("XCACHE_PUBLISH_CONFIRM")!=CONFIRM:
        fail("Explicit publication confirmation is required")
    command("git","merge-base","--is-ancestor",commit,"refs/remotes/origin/main")
    runs=gh("/actions/runs?head_sha="+commit+"&status=success&per_page=100")
    return p.validate_runs(commit,runs.get("workflow_runs"))


def sha_file(path):
    digest=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            digest.update(chunk)
    return digest.hexdigest()


def schema_fingerprint():
    # Deliberately conservative: changed startup/storage code, dependencies
    # or collector schema require a separately reviewed migration.
    # All Backend/common/collector source and dependency/build declarations
    # are included. A routine channel release therefore cannot silently
    # change startup/import behavior; changed sources require re-enrollment.
    files=[]
    for directory in ("analytics/backend","analytics/common","analytics/collector"):
        for path in (ROOT/directory).rglob("*"):
            if path.is_file() and (path.suffix in (".py",".sql",".txt") or path.name=="Dockerfile"):
                if path.is_symlink():fail("Schema-sensitive symlink refused")
                files.append(path.relative_to(ROOT).as_posix())
    if not files:fail("Missing schema-sensitive inventory")
    h=hashlib.sha256()
    for name in sorted(files):
        h.update(name.encode()+b"\x00"+(ROOT/name).read_bytes()+b"\x00")
    return h.hexdigest()


def inspect_image(ref,kind,version,commit):
    raw=command("docker","image","inspect",ref)
    rows=json.loads(raw)
    if len(rows)!=1 or not p.DIGEST.fullmatch(rows[0]["Id"]):
        fail("Unexpected staged image identity")
    labels=rows[0].get("Config",{}).get("Labels") or {}
    if (labels.get("org.opencontainers.image.revision")!=commit
            or labels.get("org.opencontainers.image.version")!=version
            or labels.get("org.opencontainers.image.source")!=p.WEB
            or labels.get("org.xcache.schema-fingerprint")!=schema_fingerprint()):
        fail("Staged image provenance labels do not match review")
    return rows[0]


def stage(directory,version,commit):
    tests=gates("stage",version,commit)
    directory.mkdir(mode=0o700,parents=True,exist_ok=False)
    images={}
    dockerfiles={"backend":("analytics/backend/Dockerfile","analytics"),
                 "frontend":("analytics/frontend/Dockerfile","analytics/frontend")}
    for kind,(dockerfile,context) in dockerfiles.items():
        tag=stage_tag(kind,commit)
        command("docker","build","--label","org.opencontainers.image.revision="+commit,
                "--label","org.opencontainers.image.version="+version,
                "--label","org.opencontainers.image.source="+p.WEB,
                "--label","org.xcache.schema-fingerprint="+schema_fingerprint(),
                "-t",tag,"-f",dockerfile,context,timeout=1200)
        images[kind]={"tag":tag,"id":inspect_image(tag,kind,version,commit)["Id"]}
    # Exact loaded images are exercised through the existing real service
    # smoke path, not a second unverified rebuild.
    env={**os.environ,"XCACHE_STAGE_BACKEND_IMAGE":images["backend"]["tag"],
         "XCACHE_STAGE_FRONTEND_IMAGE":images["frontend"]["tag"]}
    subprocess.run(["bash","analytics/scripts/smoke.sh"],cwd=ROOT,env=env,check=True,timeout=1200)
    for kind,row in images.items():
        if inspect_image(row["tag"],kind,version,commit)["Id"]!=row["id"]:
            fail("Staged image changed during smoke validation")
        archive=directory/(kind+".tar")
        command("docker","save","-o",str(archive),row["tag"],timeout=300)
        row["archive_sha256"]=sha_file(archive)
        row["archive_name"]=archive.name
    stage_run=os.environ.get("GITHUB_RUN_ID","")
    if not stage_run.isdecimal():
        fail("Missing exact staging run identity")
    metadata={"schema":1,"repository":p.REPOSITORY,"version":version,"commit":commit,
              "tests":tests,"stage_run":int(stage_run),"images":images,"schema_fingerprint":schema_fingerprint()}
    (directory/"stage.json").write_bytes(p.canonical(metadata))
    print("Both exact staged images were tested and archived. No publication occurred.")


def stage_run_check(stage_id,version,commit):
    if not stage_id.isdecimal() or not 1<=int(stage_id)<=2**53-1:
        fail("Invalid staging run ID")
    run=gh("/actions/runs/"+stage_id)
    if (run.get("id")!=int(stage_id) or run.get("head_sha")!=commit or run.get("head_branch")!="main"
            or run.get("event")!="workflow_dispatch" or run.get("conclusion")!="success"
            or run.get("status")!="completed" or run.get("path")!=STAGE_WORKFLOW
            or (run.get("head_repository") or {}).get("full_name")!=p.REPOSITORY):
        fail("The exact main-branch staging workflow must have succeeded")


def publish(directory,version,commit,stage_id,artifact_id):
    gates("publish",version,commit)
    stage_run_check(stage_id,version,commit)
    if not artifact_id.isdecimal() or not 1<=int(artifact_id)<=2**53-1:
        fail("Invalid staging artifact ID")
    artifact=gh("/actions/artifacts/"+artifact_id)
    if (artifact.get("id")!=int(artifact_id) or artifact.get("name")!="xcache-product-release-stage"
            or artifact.get("expired") is not False or not isinstance(artifact.get("digest"),str)
            or not p.DIGEST.fullmatch(artifact["digest"])
            or (artifact.get("workflow_run") or {}).get("id")!=int(stage_id)
            or (artifact.get("workflow_run") or {}).get("head_sha")!=commit):
        fail("Staging artifact provenance not verified")
    if gh("/git/ref/tags/"+version,allow_404=True) is not None or gh("/releases/tags/"+version,allow_404=True) is not None:
        fail("Release/tag already exists; choose a fresh version")
    raw=(directory/"stage.json").read_bytes()
    if len(raw)>p.MANIFEST_LIMIT:
        fail("Invalid staging record")
    meta=json.loads(raw)
    if (set(meta)!={"schema","repository","version","commit","tests","stage_run","images","schema_fingerprint"} or meta["schema"]!=1
            or meta["repository"]!=p.REPOSITORY or meta["version"]!=version or meta["commit"]!=commit
            or meta["schema_fingerprint"]!=schema_fingerprint() or meta["stage_run"]!=int(stage_id) or set(meta["images"])!=set(p.IMAGE_REPOS)):
        fail("Staged metadata does not match publication approval")
    runs=gh("/actions/runs?head_sha="+commit+"&status=success&per_page=100")
    p.validate_runs(commit,runs.get("workflow_runs"),meta["tests"])
    # Do not publish without a pre-enrolled Ed25519 signing key. Never log it.
    try:
        private=base64.b64decode(os.environ["XCACHE_RELEASE_SIGNING_KEY_B64"],validate=True)
        if not 30<=len(private)<=8192:
            raise ValueError()
    except Exception:
        fail("Protected release signing key is not configured")
    images={}
    # Verify both exact archives before any publication.
    for kind,row in meta["images"].items():
        if (set(row)!={"tag","id","archive_name","archive_sha256"} or row["tag"]!=stage_tag(kind,commit)
                or row["archive_name"]!=kind+".tar" or not p.DIGEST.fullmatch(row["id"])
                or not p.SHA256.fullmatch(row["archive_sha256"])):
            fail("Unexpected staged archive identities")
        archive=directory/(kind+".tar")
        if sha_file(archive)!=row["archive_sha256"]:
            fail("Staged image archive checksum differs")
        command("docker","load","-i",str(archive),timeout=300)
        if inspect_image(row["tag"],kind,version,commit)["Id"]!=row["id"]:
            fail("Staged image ID differs")
    with tempfile.TemporaryDirectory(prefix="xcache-release-sign-") as secret_dir:
        key=Path(secret_dir)/"release-key.pem"
        fd=os.open(key,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"wb") as stream:
            stream.write(private)
        private=None
        # Reject non-Ed25519 private keys before pushing anything.

        public=Path(secret_dir)/"public.pem"
        command("openssl","pkey","-in",str(key),"-pubout","-out",str(public))
        kind_info=command("openssl","pkey","-pubin","-in",str(public),"-text","-noout").splitlines()[0]
        if b"ED25519" not in kind_info:
            fail("Release signing key must be Ed25519")
        # Publication, unlike staging, is explicitly requested and protected.
        for kind,row in meta["images"].items():
            repo=p.IMAGE_REPOS[kind]
            ref=repo+":"+version
            command("docker","tag",row["id"],ref)
            command("docker","push",ref,timeout=600)
            observed=inspect_image(ref,kind,version,commit)
            digests={d for d in observed.get("RepoDigests",[]) if isinstance(d,str)
                     and d.startswith(repo+"@") and p.DIGEST.fullmatch(d[len(repo)+1:])}
            if len(digests)!=1:
                fail("Published image digest could not be verified")
            digest=digests.pop()
            command("docker","pull",digest,timeout=600)
            if inspect_image(digest,kind,version,commit)["Id"]!=row["id"]:
                fail("Published digest does not identify the exact tested staged image")
            images[kind]={"ref":digest,"id":row["id"]}
        manifest={"schema":1,"repository":p.REPOSITORY,"version":version,"commit":commit,
                  "published_at":datetime.now(timezone.utc).isoformat(),"scope":"legacy-web-v1",
                  "images":images,"tests":meta["tests"],"schema_fingerprint":schema_fingerprint()}
        p.validate(manifest)
        manifest_path=directory/p.MANIFEST_NAME
        signature_path=directory/p.SIGNATURE_NAME
        manifest_path.write_bytes(p.canonical(manifest))
        command("openssl","pkeyutl","-sign","-rawin","-inkey",str(key),"-in",str(manifest_path),"-out",str(signature_path))
        if signature_path.stat().st_size!=64:
            fail("Unexpected Ed25519 signature length")
        command("openssl","pkeyutl","-verify","-rawin","-pubin","-inkey",str(public),
                "-in",str(manifest_path),"-sigfile",str(signature_path))
    # Only now create the exact immutable tag and a draft release. A failure
    # leaves no new stable release; an incomplete draft/tag needs review.
    gh("/git/refs","POST",{"ref":"refs/tags/"+version,"sha":commit})
    release=gh("/releases","POST",{"tag_name":version,"target_commitish":commit,
        "name":"XCache "+version,"body":"Approved tested XCache web release. See signed manifest.",
        "draft":True,"prerelease":False})
    number=release.get("id")
    if type(number) is not int or release.get("draft") is not True:
        fail("Draft release creation not confirmed")
    command("gh","release","upload",version,str(manifest_path),str(signature_path),"--repo",p.REPOSITORY)
    assets=gh("/releases/"+str(number)+"/assets")
    for path in (manifest_path,signature_path):
        matching=[a for a in assets if a.get("name")==path.name]
        if len(matching)!=1 or matching[0].get("digest")!="sha256:"+sha_file(path):
            fail("Uploaded release asset checksum not verified; draft retained")
    tag=gh("/git/ref/tags/"+version)
    if (tag.get("ref")!="refs/tags/"+version or (tag.get("object") or {}).get("sha")!=commit
            or (tag.get("object") or {}).get("type")!="commit"):
        fail("Release tag does not reference exact tested commit; draft retained")
    completed=gh("/releases/"+str(number),"PATCH",{"draft":False,"make_latest":"true"})
    if completed.get("draft") is not False or completed.get("prerelease") is not False or completed.get("tag_name")!=version:
        fail("Publication status uncertain; verify release before retrying")
    print("Published official tested release "+version+" at "+commit+". No host was updated.")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=("stage","publish"))
    parser.add_argument("--version",required=True)
    parser.add_argument("--commit",required=True)
    parser.add_argument("--directory",required=True,type=Path)
    parser.add_argument("--stage-run")
    parser.add_argument("--artifact-id")
    args=parser.parse_args()
    if args.mode=="stage":
        if args.stage_run is not None or args.artifact_id is not None:fail("Unexpected staging input")
        stage(args.directory,args.version,args.commit)
    else:
        if args.stage_run is None or args.artifact_id is None:fail("Exact approved staging run and artifact IDs required")
        publish(args.directory,args.version,args.commit,args.stage_run,args.artifact_id)


if __name__=="__main__":
    main()
