"""Read-only discovery for a separate signed service catalog.

The operator selects only a fixed service. No URL, registry tag, digest or
publisher credential is accepted from a browser. Root independently verifies
the detached signature against the enrolled key before any execution.
"""
import base64
import hashlib
import threading
import time

from backend.product_release import GitHub, RemoteHTTP, RemoteUnavailable, asset_record
from common import release_protocol as p

MANIFEST="xcache-service-updates.json"
SIGNATURE="xcache-service-updates.sig"


def discover(github):
    try:
        release=github.get("/releases/latest")
    except RemoteHTTP as e:
        if e.status!=404:raise
        repo=github.repository()
        if repo.get("full_name")!=p.REPOSITORY or repo.get("private") is not False:raise RemoteUnavailable("Release source unavailable")
        return {"state":"not-published"}
    if (not isinstance(release,dict) or release.get("draft") is not False or release.get("prerelease") is not False
            or not isinstance(release.get("tag_name"),str) or not p.VERSION.fullmatch(release["tag_name"])):
        raise RemoteUnavailable("Stable service release unavailable")
    version=release["tag_name"]
    assets=release.get("assets",[])
    if not isinstance(assets,list):raise RemoteUnavailable("Invalid release metadata")
    if not any(a.get("name") in (MANIFEST,SIGNATURE) for a in assets if isinstance(a,dict)):
        return {"state":"not-published"}
    result={"state":"available"}
    for name,key,limit in ((MANIFEST,"manifest",4096),(SIGNATURE,"signature",64)):
        item=asset_record(release,version,name,limit)
        data=github.request(p.WEB+"/releases/download/"+version+"/"+name,limit,asset=True)
        if len(data)!=item["size"] or "sha256:"+hashlib.sha256(data).hexdigest()!=item["digest"] or (key=="signature" and len(data)!=64):
            raise RemoteUnavailable("Service release artifact digest differs")
        result[key]=base64.b64encode(data).decode("ascii")
    return result


class CatalogCache:
    def __init__(self,factory=GitHub,clock=time.monotonic):
        self.factory,self.clock=factory,clock
        self.lock=threading.Lock();self.result=None;self.checked=0
    def check(self):
        with self.lock:
            now=self.clock()
            if self.result is not None and now-self.checked<60:return dict(self.result)
            client=self.factory()
            try:self.result=discover(client)
            except (RemoteUnavailable,p.InvalidRelease,TypeError,ValueError,KeyError,AttributeError):self.result={"state":"unavailable"}
            finally:client.close()
            self.checked=self.clock()
            return dict(self.result)


service_catalog_cache=CatalogCache()
