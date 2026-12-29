import json
import httpx
import pytest
from common import release_protocol as p
from backend import product_release as r

COMMIT="a"*40
OLDER="b"*40
VERSION="v1.2.3"

def inventory(rev=COMMIT,other=None):
    return {"containers":[{"name":r.REVISION_NAMES[0],"running":{"revision":rev,"id":"sha256:"+"2"*64}},
                          {"name":r.REVISION_NAMES[1],"running":{"revision":other or rev,"id":"sha256:"+"2"*64}}]}

class GitHubFixture:
    def __init__(self):
        self.calls=[]
        self.manifest={"schema":1,"repository":p.REPOSITORY,"version":VERSION,
                       "commit":COMMIT,"schema_fingerprint":"4"*64,"published_at":"2026-12-29T12:00:00Z","scope":"legacy-web-v1",
                       "images":{k:{"ref":v+"@sha256:"+"1"*64,"id":"sha256:"+"2"*64} for k,v in p.IMAGE_REPOS.items()},
                       "tests":{name:i for i,name in enumerate(p.WORKFLOWS,1)}}
        self.signature=b"s"*64
        self.compare_status="ahead"
        self.missing=False
        self.repo_unavailable=False
        self.draft=False
        self.bad_digest=False
        self.bad_tag=False
        self.failed_ci=False

    def close(self):
        pass

    def repository(self):
        self.calls.append("repository")
        if self.repo_unavailable:
            raise r.RemoteUnavailable()
        return {"full_name":p.REPOSITORY,"private":False}

    def raw(self,name):
        return p.canonical(self.manifest) if name==p.MANIFEST_NAME else self.signature

    def get(self,path):
        self.calls.append(path)
        if path=="/releases/latest":
            if self.missing:
                raise r.RemoteHTTP(404)
            return {"draft":self.draft,"prerelease":False,"tag_name":VERSION,
                "published_at":"2026-12-29T12:00:00Z","assets":[
                {"name":name,"state":"uploaded","size":len(self.raw(name)),
                 "digest":"sha256:"+("0"*64 if self.bad_digest else p.sha(self.raw(name))),
                 "browser_download_url":p.WEB+"/releases/download/"+VERSION+"/"+name}
                for name in (p.MANIFEST_NAME,p.SIGNATURE_NAME)]}
        if path=="/git/ref/tags/"+VERSION:
            return {"ref":"refs/tags/"+VERSION,"object":{"type":"commit","sha":OLDER if self.bad_tag else COMMIT}}
        if path.startswith("/actions/runs?"):
            return {"workflow_runs":[{"name":name,"workflow_id":ident,"head_sha":COMMIT,
                 "id":self.manifest["tests"][name],"status":"completed","conclusion":"failure" if self.failed_ci else "success","event":"pull_request"}
                 for name,ident in p.WORKFLOWS.items()]}
        if path.startswith("/commits/"):
            return {"sha":OLDER}
        if path.startswith("/compare/"):
            return {"status":self.compare_status}
        raise AssertionError(path)

    def asset(self,version,name,limit):
        assert version==VERSION and name in (p.MANIFEST_NAME,p.SIGNATURE_NAME)
        return self.raw(name)


def test_official_release_checked_tested_commit_and_status():
    g=GitHubFixture()
    cache=r.ReleaseCache(factory=lambda:g)
    state=cache.check(inventory())
    assert state["state"]=="up-to-date" and state["release"]["version"]==VERSION
    assert state["release"]["tested"] and not state["install_supported"]
    other=inventory();other["containers"][0]["running"]["id"]="sha256:"+"9"*64
    assert r.ReleaseCache(factory=lambda:g).check(other)["state"]=="same-source"
    assert state["release"]["signature_trust"]=="requires-local-verification"
    assert not cache.approved_bundle()
    for comparison,expected in [("ahead","new-version"),("behind","installed-ahead"),("diverged","diverged")]:
        g=GitHubFixture();g.compare_status=comparison
        cache=r.ReleaseCache(factory=lambda:g)
        state=cache.check(inventory(OLDER))
        assert state["state"]==expected
        assert bool(cache.approved_bundle())==(expected=="new-version")


def test_no_release_is_not_up_to_date_and_unavailable_distinct():
    g=GitHubFixture();g.missing=True
    assert r.ReleaseCache(factory=lambda:g).check(inventory())["state"]=="not-published"
    g.repo_unavailable=True
    assert r.ReleaseCache(factory=lambda:g).check(inventory())["state"]=="network-unavailable"


@pytest.mark.parametrize("flag",["draft","bad_digest","bad_tag","failed_ci"])
def test_unverified_release_never_offered(flag):
    g=GitHubFixture();setattr(g,flag,True)
    cache=r.ReleaseCache(factory=lambda:g)
    assert cache.check(inventory(OLDER))["state"]=="unverified-release"
    assert cache.approved_bundle() is None


def test_reject_arbitrary_images_duplicate_manifest_and_nonsemver():
    g=GitHubFixture()
    g.manifest["images"]["frontend"]["ref"]="docker.io/unknown/latest@sha256:"+"1"*64
    with pytest.raises(p.InvalidRelease):
        p.validate(g.manifest)
    with pytest.raises(p.InvalidRelease):
        p.decode(b'{"schema":1,"schema":2}')
    g=GitHubFixture();g.manifest["version"]="main"
    with pytest.raises(p.InvalidRelease):
        p.validate(g.manifest)


def test_manual_cache_throttle_and_identity_change_not_inherit_badge():
    clock=[1000]
    g=GitHubFixture();cache=r.ReleaseCache(clock=lambda:clock[0],factory=lambda:g)
    assert cache.check(inventory(OLDER))["state"]=="new-version"
    calls=len(g.calls)
    assert cache.check(inventory(OLDER),force=True)["cached"]
    assert len(g.calls)==calls
    assert cache.check(inventory(COMMIT,OLDER),force=True)["state"]=="installed-unknown"
    clock[0]+=61
    assert cache.check(inventory(COMMIT,OLDER),force=True)["state"]=="mixed"
    assert cache.approved_bundle() is None


def test_no_external_redirect_or_caller_url():
    seen=[]
    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(302,headers={"Location":"https://evil.example/file"})
    client=httpx.Client(transport=httpx.MockTransport(handler),follow_redirects=False)
    g=r.GitHub(client=client)
    with pytest.raises(r.RemoteUnavailable):
        g.asset(VERSION,p.MANIFEST_NAME,8192)
    assert seen==[p.WEB+"/releases/download/"+VERSION+"/"+p.MANIFEST_NAME]
    with pytest.raises(r.RemoteUnavailable):
        g.get("https://evil.example/")
    with pytest.raises(r.RemoteUnavailable):
        g.asset("../../x",p.MANIFEST_NAME,8192)
    g.close()
