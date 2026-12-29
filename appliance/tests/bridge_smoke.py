#!/usr/bin/env python3
"""Real pinned cache image + guarded default Compose bridge on a disposable CI VM.

Only TEST-NET fixture traffic and a synthetic TLS certificate are used. This
script deliberately refuses normal hosts or pre-existing appliance resources.
"""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

BASE = Path("/opt/lancache")
CONFIG = Path("/etc/xcache")
ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "appliance/sni-guard/xcache-sni-guard"
HOST = "192.0.2.1"
ORIGIN = "192.0.2.2"
NS = "xcache-bridge-ci"
VETH = "xc-ci-host"
PEER = "xc-ci-peer"
PAYLOAD = b"XCache disposable bridge fixture\n" * 256
COMPOSE = ("docker", "compose", "-f", str(BASE/"compose.yaml"), "-f", str(BASE/"fixture-dns.yaml"))


def run(args, *, check=True, timeout=30, cwd=None, capture=True):
    return subprocess.run(tuple(map(str,args)), cwd=cwd, check=check, timeout=timeout,
                          stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                          stderr=subprocess.PIPE, text=True)


def inspect(*args):
    return json.loads(run(args).stdout)


def guarded(action):
    return json.loads(run((sys.executable, GUARD, action), timeout=70).stdout)


def wait_ready():
    end = time.monotonic() + 180
    while time.monotonic() < end:
        if run(("docker","exec","lancache","nginx","-t"),check=False).returncode == 0:
            try:
                for port in (80,443):
                    with socket.create_connection(("127.0.0.1",port),timeout=2):
                        pass
                return
            except OSError:
                pass
        time.sleep(2)
    raise RuntimeError("Pinned cache image did not become ready.")


def request(host, port, path, *, cert=None, expected=True):
    scheme = "https" if port == 443 else "http"
    args = ["ip","netns","exec",NS,"curl","--noproxy","*","-sS","--max-time","12",
            "--resolve",f"{host}:{port}:{HOST}","-D","-",f"{scheme}://{host}{path}"]
    if cert:
        args += ["--cacert",str(cert)]
    result = run(args, check=False, timeout=20)
    if not expected:
        # A self-target may return a proxy error, but must never return the
        # legitimate fixture origin payload.
        assert PAYLOAD.decode() not in result.stdout
        return result
    assert result.returncode == 0, "Fixture request did not complete."
    assert PAYLOAD.decode() in result.stdout, "Fixture origin response missing."
    return result.stdout


def cache_records(path, minimum):
    """The stock image records upstream_cache_status in its access log."""
    import re
    end = time.monotonic() + 20
    records = []
    while time.monotonic() < end:
        if path.exists():
            records = []
            for line in path.read_text(errors="replace").splitlines():
                if "/xcache-ci.bin" not in line or ORIGIN not in line:
                    continue
                match = re.search(r'"(MISS|HIT|BYPASS|EXPIRED|STALE|UPDATING|REVALIDATED)"', line)
                if match:
                    records.append(match.group(1))
            if len(records) >= minimum:
                return records
        time.sleep(1)
    raise AssertionError(f"Expected {minimum} cache access records with preserved client address; got {records!r}.")


def rejected_count(status):
    return sum(int(v.get("packets",0)) for v in status.get("rejected",{}).values())


def main():
    if os.geteuid() != 0 or os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("This test runs only on a disposable GitHub Actions VM.")
    if BASE.exists() or CONFIG.exists():
        raise RuntimeError("Refusing to overwrite an existing appliance.")
    if run(("docker","container","inspect","lancache"),check=False).returncode == 0:
        raise RuntimeError("Refusing existing cache container.")
    if run(("docker","network","inspect","lancache_default"),check=False).returncode == 0:
        raise RuntimeError("Refusing existing cache network.")
    for name in ("lancache_cachedomains","lancache_wwwdata"):
        if run(("docker","volume","inspect",name),check=False).returncode == 0:
            raise RuntimeError("Refusing existing cache volumes.")
    if NS in run(("ip","netns","list")).stdout or run(("ip","link","show",VETH),check=False).returncode == 0:
        raise RuntimeError("Refusing existing network fixture.")
    if run(("nft","list","table","inet","xcache_sni_guard"),check=False).returncode == 0:
        raise RuntimeError("Refusing existing guard table.")
    if not GUARD.is_file():
        raise RuntimeError("Reviewed bridge guard must be integrated first.")
    with tempfile.TemporaryDirectory(prefix="xcache-bridge-ci-") as directory:
        fixture = Path(directory)
        origin = dns = None
        try:
            BASE.mkdir(mode=0o755)
            CONFIG.mkdir(mode=0o755)
            (BASE/"hooks").mkdir()
            (fixture/"cache").mkdir(); (fixture/"logs").mkdir()
            shutil.copyfile(ROOT/"appliance/compose.yaml", BASE/"compose.yaml")
            hook = BASE/"hooks/90_xcache_tuning.sh"
            shutil.copyfile(ROOT/"appliance/hooks/90_xcache_tuning.sh", hook); hook.chmod(0o755)
            # Test-only service DNS override: the actual cache still queries
            # Docker embedded 127.0.0.11, forwarding to fixture DNS. The
            # deployed stock template has no forced direct upstream list.
            (BASE/"fixture-dns.yaml").write_text(json.dumps({"services":{"monolithic":{"dns":[HOST]}}}))
            env = BASE/".env"
            env.write_text(f"CACHE_ROOT={fixture}\nCACHE_DISK_SIZE=2g\nCACHE_INDEX_SIZE=500m\n"
                           "MIN_FREE_DISK=1g\nCACHE_MAX_AGE=1d\nNGINX_WORKER_PROCESSES=2\n"
                           "XCACHE_WORKER_CONNECTIONS=4096\nXCACHE_THREAD_COUNT=4\n"
                           "UPSTREAM_DNS=127.0.0.11\nLOGFILE_RETENTION=1\nTZ=UTC\n")
            env.chmod(0o640)
            conf = CONFIG/"sni-guard.json"
            conf.write_text('{"schema":1,"public_nat_aliases":[]}\n'); conf.chmod(0o600)
            cert=fixture/"cert.pem"; key=fixture/"key.pem"
            run(("openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1",
                 "-subj","/CN=fixture.tls.example","-addext","subjectAltName=DNS:fixture.tls.example",
                 "-keyout",key,"-out",cert))
            run(("ip","netns","add",NS)); run(("ip","link","add",VETH,"type","veth","peer","name",PEER))
            run(("ip","link","set",PEER,"netns",NS)); run(("ip","addr","add",HOST+"/30","dev",VETH))
            run(("ip","link","set",VETH,"up")); run(("ip","netns","exec",NS,"ip","link","set","lo","up"))
            run(("ip","netns","exec",NS,"ip","addr","add",ORIGIN+"/30","dev",PEER))
            run(("ip","netns","exec",NS,"ip","link","set",PEER,"up"))
            origin=subprocess.Popen(("ip","netns","exec",NS,sys.executable,
                                     str(ROOT/"appliance/tests/bridge_origin_fixture.py"),
                                     str(cert),str(key)),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            dns=subprocess.Popen((sys.executable,str(ROOT/"appliance/tests/bridge_origin_fixture.py"),
                                  "--dns"),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            time.sleep(1)
            assert origin.poll() is None and dns.poll() is None, "Disposable origin/DNS failed to start."
            config=inspect(*COMPOSE,"config","--format","json")
            svc=config["services"]["monolithic"]
            assert config["name"]=="lancache" and set(svc["networks"])=={"default"}
            assert set((str(x["published"]),x["target"],x.get("protocol","tcp")) for x in svc["ports"])=={("80",80,"tcp"),("443",443,"tcp")}
            assert svc.get("network_mode") is None
            assert svc["environment"]["UPSTREAM_DNS"]=="127.0.0.11"
            run(COMPOSE+("pull",),timeout=240)
            run(COMPOSE+("create",),timeout=120)
            stopped=inspect("docker","inspect","lancache")[0]
            assert not stopped["State"]["Running"]
            # The exact real helper creates the pre-DNAT bridge guard before
            # any service/listener activation; no generic nftables service.
            guarded("prepare")
            run(COMPOSE+("up","-d","--force-recreate","--wait","--wait-timeout","180"),timeout=220)
            guarded("apply")
            status=guarded("status")
            assert status["matches_config"] and status["scope"]["mode"]=="bridge"
            wait_ready()
            nginx=run(("docker","exec","lancache","nginx","-T"),timeout=20).stdout
            assert "resolver 127.0.0.11" in nginx, "Cache must use Docker embedded DNS."
            live=inspect("docker","inspect","lancache")[0]
            assert live["HostConfig"]["NetworkMode"]=="lancache_default"
            assert set(live["NetworkSettings"]["Ports"]) >= {"80/tcp","443/tcp"}
            assert not any(p.startswith("53/") and value for p,value in live["NetworkSettings"]["Ports"].items())
            network=inspect("docker","network","inspect","lancache_default")[0]
            assert network["Driver"]=="bridge" and len(network["Containers"])==1
            volumes={m["Name"] for m in live["Mounts"] if m["Type"]=="volume"}
            assert {"lancache_cachedomains","lancache_wwwdata"} <= volumes
            request("archive.ubuntu.com",80,"/xcache-ci.bin")
            request("archive.ubuntu.com",80,"/xcache-ci.bin")
            wait_log=fixture/"logs/access.log"
            records=cache_records(wait_log,2)
            assert records[:2]==["MISS","HIT"], f"Expected MISS/HIT, got {records!r}."
            request("fixture.tls.example",443,"/xcache-ci.bin",cert=cert)
            before=rejected_count(guarded("status"))
            request("self.fixture.example",443,"/xcache-ci.bin",cert=cert,expected=False)
            assert rejected_count(guarded("status"))>before, "Expected guarded host hairpin rejection."
            # Recreate with pre-guard armed, then tighten actual endpoint;
            # reused object directory and project volumes must remain intact.
            guarded("prepare")
            run(COMPOSE+("up","-d","--force-recreate","--wait","--wait-timeout","180"),timeout=220)
            guarded("apply"); wait_ready()
            assert guarded("status")["matches_config"]
            request("archive.ubuntu.com",80,"/xcache-ci.bin")
            assert cache_records(wait_log,3)[-1]=="HIT", "Expected persistent cache HIT."
            after=inspect("docker","inspect","lancache")[0]
            assert {m["Name"] for m in after["Mounts"] if m["Type"]=="volume"}==volumes
            print("Pinned bridge cache: published 80/443, client IP preserved, MISS/HIT retained after recreate, TLS pass-through and real self-loop guard verified.")
        except Exception as error:
            for log in ("access.log","error.log","stream-access.log","stream-error.log"):
                path=fixture/"logs"/log
                if path.exists():
                    print(f"Fixture {log}: "+path.read_text(errors="replace")[-4000:],file=sys.stderr)
            if BASE.exists():
                logs=run(COMPOSE+("logs","--tail","100"),check=False,timeout=30)
                print(logs.stdout[-16000:],file=sys.stderr)
            raise
        finally:
            for process in (origin,dns):
                if process is not None:
                    process.terminate()
                    try: process.wait(timeout=5)
                    except subprocess.TimeoutExpired: process.kill();process.wait()
            if BASE.exists():
                run(COMPOSE+("stop",),check=False,timeout=120)
                if GUARD.is_file():
                    run((sys.executable,GUARD,"remove"),check=False,timeout=60)
                run(COMPOSE+("down","--volumes"),check=False,timeout=120)
                shutil.rmtree(BASE)
            if CONFIG.exists():
                shutil.rmtree(CONFIG)
            run(("ip","link","del",VETH),check=False)
            run(("ip","netns","del",NS),check=False)


if __name__=="__main__":
    main()
