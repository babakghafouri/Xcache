"""Bounded read-only same-repository release discovery.

No client-supplied URL, token, branch, command or target. Official HTTPS
metadata and artifact digests are validated; privileged installation must
also independently verify the root-trusted detached signature.
"""
import json
import re
import threading
import time
from urllib.parse import urlsplit

import httpx
from common import release_protocol as p

CACHE_SECONDS=1800
MIN_MANUAL_SECONDS=60
MAX_RESPONSE=2*1024*1024
REDIRECT_HOSTS={"release-assets.githubusercontent.com","objects.githubusercontent.com",
                "github-releases.githubusercontent.com"}
REVISION_NAMES=("lancache-analytics-backend-1","lancache-analytics-frontend-1")


class RemoteUnavailable(Exception):
    pass


class RemoteHTTP(RemoteUnavailable):
    def __init__(self,status):
        self.status=status
        super().__init__("Release source unavailable")


class GitHub:
    def __init__(self,deadline=None,client=None):
        self.deadline=deadline or time.monotonic()+14
        self.client=client or httpx.Client(timeout=httpx.Timeout(4,connect=3),
            follow_redirects=False,trust_env=False,
            headers={"Accept":"application/vnd.github+json","User-Agent":"XCache-release-check/1",
                     "X-GitHub-Api-Version":"2022-11-28"})

    def close(self):
        self.client.close()

    def request(self,url,limit=MAX_RESPONSE,asset=False):
        for redirect in range(3):
            parsed=urlsplit(url)
            allowed=({"github.com"}|REDIRECT_HOSTS) if asset else {"api.github.com"}
            if (parsed.scheme!="https" or parsed.hostname not in allowed or parsed.username or parsed.password
                    or parsed.port not in (None,443) or (not asset and not parsed.path.startswith("/repos/"+p.REPOSITORY+"/"))):
                raise RemoteUnavailable("Unsafe release source")
            remaining=self.deadline-time.monotonic()
            if remaining<=0:
                raise RemoteUnavailable("Release check timed out")
            try:
                with self.client.stream("GET",url,timeout=min(4,remaining),
                        headers={"Accept":"application/octet-stream"} if asset else {}) as response:
                    if response.status_code in (301,302,303,307,308):
                        if not asset:
                            raise RemoteUnavailable("Unexpected API redirect")
                        target=response.headers.get("location","")
                        # Only the release CDN may receive a redirected asset request.
                        if urlsplit(target).hostname not in REDIRECT_HOSTS:
                            raise RemoteUnavailable("Unexpected asset redirect")
                        url=target
                        continue
                    if response.status_code!=200:
                        raise RemoteHTTP(response.status_code)
                    length=response.headers.get("content-length")
                    if length and (not length.isdecimal() or int(length)>limit):
                        raise RemoteUnavailable("Release response too large")
                    data=bytearray()
                    for block in response.iter_bytes():
                        if time.monotonic()>self.deadline or len(data)+len(block)>limit:
                            raise RemoteUnavailable("Release response too large or slow")
                        data.extend(block)
                    return bytes(data)
            except httpx.HTTPError:
                raise RemoteUnavailable("GitHub not reachable") from None
        raise RemoteUnavailable("Too many release redirects")

    def get(self,path):
        if not isinstance(path,str) or not path.startswith("/"):
            raise RemoteUnavailable("Invalid fixed API path")
        try:
            return json.loads(self.request(p.API+path))
        except (ValueError,TypeError):
            raise RemoteUnavailable("Invalid GitHub response") from None

    def repository(self):
        # The repository endpoint itself differs from subresources.
        remaining=self.deadline-time.monotonic()
        if remaining<=0:
            raise RemoteUnavailable("Release check timed out")
        try:
            with self.client.stream("GET",p.API,timeout=min(4,remaining)) as r:
                if r.status_code!=200:
                    raise RemoteHTTP(r.status_code)
                raw=bytearray()
                for block in r.iter_bytes():
                    if len(raw)+len(block)>MAX_RESPONSE or time.monotonic()>self.deadline:
                        raise RemoteUnavailable("Repository response too large or slow")
                    raw.extend(block)
                return json.loads(raw)
        except (httpx.HTTPError,ValueError):
            raise RemoteUnavailable("Repository unavailable") from None

    def asset(self,version,name,limit):
        if not p.VERSION.fullmatch(version) or name not in (p.MANIFEST_NAME,p.SIGNATURE_NAME):
            raise RemoteUnavailable("Unapproved release asset path")
        return self.request(p.WEB+"/releases/download/"+version+"/"+name,limit,asset=True)


def installed_identity(inventory):
    if not isinstance(inventory,dict):
        return {"revision":None,"state":"unknown"}
    containers=inventory.get("containers")
    if not isinstance(containers,list):
        return {"revision":None,"state":"unknown"}
    values=[]
    ids={}
    for name in REVISION_NAMES:
        row=next((v for v in containers if isinstance(v,dict) and v.get("name")==name),{})
        running=row.get("running")
        rev=running.get("revision") if isinstance(running,dict) else None
        if not isinstance(rev,str) or not p.REVISION.fullmatch(rev):
            return {"revision":None,"state":"unknown"}
        values.append(rev)
        ident=running.get('id')
        kind='backend' if name==REVISION_NAMES[0] else 'frontend'
        ids[kind]=ident if isinstance(ident,str) and p.DIGEST.fullmatch(ident) else None
    if values[0]!=values[1]:
        return {"revision":None,"state":"mixed"}
    return {"revision":values[0],"state":"known","ids":ids}


def asset_record(release,version,name,limit):
    matches=[a for a in release.get("assets",[]) if isinstance(a,dict) and a.get("name")==name]
    if len(matches)!=1:
        raise p.InvalidRelease("Required release asset missing or duplicated")
    a=matches[0]
    if (a.get("state")!="uploaded" or type(a.get("size")) is not int or not 1<=a["size"]<=limit or
            not isinstance(a.get("digest"),str) or not p.DIGEST.fullmatch(a["digest"]) or
            a.get("browser_download_url")!=p.WEB+"/releases/download/"+version+"/"+name):
        raise p.InvalidRelease("Invalid release asset metadata")
    return a


def checked_asset(github,version,record,name,limit):
    data=github.asset(version,name,limit)
    if len(data)!=record["size"] or "sha256:"+p.sha(data)!=record["digest"]:
        raise p.InvalidRelease("Release asset digest mismatch")
    return data


def tag_commit(github,version):
    data=github.get("/git/ref/tags/"+version)
    if data.get("ref")!="refs/tags/"+version:
        raise p.InvalidRelease("Unexpected release tag")
    obj=data.get("object")
    if not isinstance(obj,dict) or not isinstance(obj.get("sha"),str) or not p.COMMIT.fullmatch(obj["sha"]):
        raise p.InvalidRelease("Missing immutable tag object")
    if obj.get("type")=="tag":
        obj=github.get("/git/tags/"+obj["sha"]).get("object")
    if not isinstance(obj,dict) or obj.get("type")!="commit" or not isinstance(obj.get("sha"),str) or not p.COMMIT.fullmatch(obj["sha"]):
        raise p.InvalidRelease("Release tag does not reference an exact commit")
    return obj["sha"]


def official_release(github):
    try:
        release=github.get("/releases/latest")
    except RemoteHTTP as exc:
        if exc.status!=404:
            raise
        # A public, verified repository with no latest release is different
        # from a missing/private/inaccessible repository.
        repo=github.repository()
        if repo.get("full_name")!=p.REPOSITORY or repo.get("private") is not False:
            raise RemoteUnavailable("Public release source unavailable")
        return None
    if (not isinstance(release,dict) or release.get("draft") is not False
            or release.get("prerelease") is not False or not p.valid_timestamp(release.get("published_at"))
            or not isinstance(release.get("tag_name"),str) or not p.VERSION.fullmatch(release["tag_name"])):
        raise p.InvalidRelease("No supported official tested release")
    version=release["tag_name"]
    manifest_record=asset_record(release,version,p.MANIFEST_NAME,p.MANIFEST_LIMIT)
    signature_record=asset_record(release,version,p.SIGNATURE_NAME,p.SIGNATURE_LIMIT)
    raw=checked_asset(github,version,manifest_record,p.MANIFEST_NAME,p.MANIFEST_LIMIT)
    sig=checked_asset(github,version,signature_record,p.SIGNATURE_NAME,p.SIGNATURE_LIMIT)
    if len(sig)!=64:
        raise p.InvalidRelease("Unexpected signature format")
    manifest=p.validate(p.decode(raw))
    if manifest["version"]!=version or tag_commit(github,version)!=manifest["commit"]:
        raise p.InvalidRelease("Release metadata and tested commit differ")
    runs=github.get("/actions/runs?head_sha="+manifest["commit"]+"&status=success&per_page=100")
    p.validate_runs(manifest["commit"],runs.get("workflow_runs"),manifest["tests"])
    return {"manifest":manifest,"raw":raw,"signature":sig,"sha256":p.sha(raw),
            "published_at":release["published_at"],"url":p.WEB+"/releases/tag/"+version}


def compare(github,installed,manifest):
    if installed["state"]!="known":
        return "mixed" if installed["state"]=="mixed" else "installed-unknown"
    rev=installed["revision"]
    exact_images=all(installed.get("ids",{}).get(kind)==row["id"] for kind,row in manifest["images"].items())
    if rev==manifest["commit"]:
        return "up-to-date" if exact_images else "same-source"
    # Resolve short local image labels through the same repository; never
    # infer equality merely from a short prefix.
    current=github.get("/commits/"+rev)
    full=current.get("sha")
    if not isinstance(full,str) or not p.COMMIT.fullmatch(full) or not full.startswith(rev):
        return "installed-unknown"
    if full==manifest["commit"]:
        return "up-to-date" if exact_images else "same-source"
    result=github.get("/compare/"+full+"..."+manifest["commit"]+"?per_page=1")
    return {"ahead":"new-version","behind":"installed-ahead","diverged":"diverged",
            "identical":"up-to-date" if exact_images else "same-source"}.get(result.get("status"),"comparison-unavailable")


class ReleaseCache:
    def __init__(self,clock=time.time,factory=GitHub):
        self.clock,self.factory=clock,factory
        self.lock=threading.Lock()
        self.value=None
        self.bundle=None
        self.identity=None
        self.checked=0
        self.last_success=None

    def public(self):
        return dict(self.value or {"state":"not-checked","checked_at":None,"last_success_at":None,
                                   "release":None,"installed_revision":None,"install_supported":False})

    def check(self,inventory,force=False):
        installed=installed_identity(inventory)
        now=self.clock()
        with self.lock:
            if self.value is not None and installed==self.identity and now-self.checked < (MIN_MANUAL_SECONDS if force else CACHE_SECONDS):
                return {**self.public(),"cached":True}
            if self.value is not None and now-self.checked < MIN_MANUAL_SECONDS:
                # A changed/unknown local identity cannot inherit an up-to-date or
                # new-version badge from a different installed revision.
                if installed!=self.identity:
                    return {"state":"installed-unknown","checked_at":self.checked,
                            "last_success_at":self.last_success,"release":None,
                            "installed_revision":installed["revision"],"install_supported":False,"cached":True}
            github=self.factory()
            self.bundle=None
            summary={"state":"network-unavailable","release":None,
                     "installed_revision":installed["revision"],"install_supported":False}
            try:
                release=official_release(github)
                if release is None:
                    summary["state"]="not-published"
                else:
                    manifest=release["manifest"]
                    summary["release"]={"version":manifest["version"],"commit":manifest["commit"],
                        "published_at":release["published_at"],"url":release["url"],
                        "tested":True,"signature_trust":"requires-local-verification"}
                    try:
                        summary["state"]=compare(github,installed,manifest)
                    except RemoteUnavailable:
                        summary["state"]="comparison-unavailable"
                    self.bundle=release
                self.last_success=self.clock()
            except p.InvalidRelease:
                summary["state"]="unverified-release"
            except (RemoteUnavailable,KeyError,TypeError,AttributeError,ValueError):
                summary["state"]="network-unavailable"
            finally:
                github.close()
            self.checked=self.clock()
            self.identity=installed
            self.value={**summary,"checked_at":self.checked,"last_success_at":self.last_success}
            return {**self.public(),"cached":False}

    def approved_bundle(self):
        with self.lock:
            if (self.value and self.value.get("state")=="new-version" and self.bundle
                    and self.clock()-self.checked<=CACHE_SECONDS):
                return self.bundle
            return None


release_cache=ReleaseCache()
