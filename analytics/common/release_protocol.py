"""Strict XCache product-release manifest shared by release CI and checker.

This schema authorizes neither a package upgrade nor arbitrary source execution.
The API only reports official tested release metadata; the separate privileged
installer must independently verify a detached root-trusted signature.
"""
import hashlib
import json
import re
from datetime import datetime

REPOSITORY = "babakghafouri/Xcache"
API = "https://api.github.com/repos/" + REPOSITORY
WEB = "https://github.com/" + REPOSITORY
VERSION = re.compile(r"v(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\Z")
COMMIT = re.compile(r"[a-f0-9]{40}\Z")
REVISION = re.compile(r"[a-f0-9]{7,40}\Z")
SHA256 = re.compile(r"[a-f0-9]{64}\Z")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}\Z")
IMAGE_REPOS = {"backend":"ghcr.io/babakghafouri/xcache-backend",
               "frontend":"ghcr.io/babakghafouri/xcache-frontend"}
WORKFLOWS = {
    "XCache analytics validation":450417895,
    "XCache appliance validation":470793474,
    "XCache offline network rehearsal":470886685,
    "XCache terminal console validation":470832791,
    "XCache storage rehearsal":470878744,
    "XCache independent disk preparation rehearsal":472955409,
    "XCache reviewed OS update rehearsal":472968299,
    "XCache SNI loop guard validation":471112669,
    "XCache once-enrolled Ubuntu update policy rehearsal":473084924,
    "XCache signed service update rehearsal":473101387,
}
MANIFEST_NAME = "xcache-release.json"
SIGNATURE_NAME = "xcache-release.json.sig"
MANIFEST_LIMIT = 8192
SIGNATURE_LIMIT = 256


class InvalidRelease(ValueError):
    pass


def strict_object(pairs):
    out={}
    for key,value in pairs:
        if key in out:
            raise InvalidRelease("Duplicate manifest field")
        out[key]=value
    return out


def decode(raw):
    if not isinstance(raw,bytes) or not 1<=len(raw)<=MANIFEST_LIMIT:
        raise InvalidRelease("Invalid manifest size")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=strict_object)
    except (UnicodeError,json.JSONDecodeError):
        raise InvalidRelease("Invalid manifest encoding") from None


def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode()+b"\n"


def valid_timestamp(value):
    if not isinstance(value,str) or len(value)>40:
        return False
    try:
        return datetime.fromisoformat(value.replace("Z","+00:00")).tzinfo is not None
    except ValueError:
        return False


def validate(obj, image_repos=IMAGE_REPOS):
    keys={"schema","repository","version","commit","published_at","scope","images","tests","schema_fingerprint"}
    if (not isinstance(obj,dict) or set(obj)!=keys or type(obj["schema"]) is not int or obj["schema"]!=1
            or obj["repository"]!=REPOSITORY or obj["scope"]!="legacy-web-v1"
            or not isinstance(obj["version"],str) or not VERSION.fullmatch(obj["version"])
            or not isinstance(obj["commit"],str) or not COMMIT.fullmatch(obj["commit"])
            or not valid_timestamp(obj["published_at"])
            or not isinstance(obj["schema_fingerprint"],str) or not SHA256.fullmatch(obj["schema_fingerprint"])):
        raise InvalidRelease("Unsupported release manifest")
    images=obj["images"]
    if not isinstance(images,dict) or set(images)!=set(image_repos):
        raise InvalidRelease("Release must contain exactly the web pair")
    for kind,repo in image_repos.items():
        row=images[kind]
        if (not isinstance(row,dict) or set(row)!={"ref","id"}
                or not isinstance(row["ref"],str) or not row["ref"].startswith(repo+"@")
                or not DIGEST.fullmatch(row["ref"][len(repo)+1:])
                or not isinstance(row["id"],str) or not DIGEST.fullmatch(row["id"])):
            raise InvalidRelease("Unpinned or unexpected service image")
    tests=obj["tests"]
    if (not isinstance(tests,dict) or set(tests)!=set(WORKFLOWS)
            or any(type(v) is not int or not 1<=v<=2**53-1 for v in tests.values())
            or len(set(tests.values()))!=len(tests)):
        raise InvalidRelease("Incomplete tested release")
    return obj


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def validate_runs(commit, runs, expected=None):
    if not isinstance(runs,list):
        raise InvalidRelease("Invalid validation record")
    selected={}
    for run in runs:
        if not isinstance(run,dict):
            continue
        name=run.get("name")
        if (name not in WORKFLOWS or run.get("workflow_id")!=WORKFLOWS[name]
                or run.get("head_sha")!=commit or run.get("status")!="completed"
                or run.get("conclusion")!="success" or type(run.get("id")) is not int
                or run.get("event") not in ("pull_request","push","workflow_dispatch")):
            continue
        if expected is not None and run["id"]!=expected.get(name):
            continue
        selected[name]=max(selected.get(name,0),run["id"])
    if set(selected)!=set(WORKFLOWS) or (expected is not None and selected!=expected):
        raise InvalidRelease("Exact successful workflow runs not verified")
    return selected
