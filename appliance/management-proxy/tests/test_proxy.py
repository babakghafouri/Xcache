import importlib.util
import json
import tempfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("proxy", Path(__file__).parents[1] / "install.py")
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)
ADDRESS = "192.168.10.50"
IMAGE = "sha256:" + "a"*64
DIR = Path("/etc/xcache/management-https/generation-abcdefgh")


def result(stdout=b"", stderr=b"", returncode=0):
    return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


class ProxyTests(unittest.TestCase):
    def test_bind_is_explicit_local_rfc1918(self):
        def runner(argv, **kwargs):
            self.assertEqual(argv, ("/usr/sbin/ip","-j","-4","addr","show"))
            return result(json.dumps([{"addr_info":[{"local":ADDRESS,"scope":"global"}]}]).encode())
        self.assertEqual(p.validate_bind(ADDRESS, runner),ADDRESS)
        for value in ("0.0.0.0","127.0.0.1","8.8.8.8","169.254.1.1","192.168.10.51","::1","10.0.0.1;exec"):
            with self.assertRaises(p.Failure):
                p.validate_bind(value,runner)

    def test_frontend_loopback_image_pin(self):
        data={"State":{"Running":True},"Image":IMAGE,
              "NetworkSettings":{"Ports":{"8080/tcp":[{"HostIp":"127.0.0.1","HostPort":"8088"}]}}}
        runner=lambda argv, **kwargs:result(json.dumps([data]).encode())
        self.assertEqual(p.frontend_image(runner), IMAGE)
        for marker in ("1","2","invalid"):
            data["Config"]={"Env":["DASHBOARD_SETUP_REQUIRED="+marker]}
            with self.assertRaisesRegex(p.Failure,"Finish local initial"):
                p.frontend_image(runner)
        data["Config"]={"Env":["DASHBOARD_SETUP_REQUIRED=0"]}
        self.assertEqual(p.frontend_image(runner),IMAGE)
        for ip in ("0.0.0.0","::","192.168.10.50"):
            data["NetworkSettings"]["Ports"]["8080/tcp"][0]["HostIp"]=ip
            with self.assertRaises(p.Failure):
                p.frontend_image(runner)

    def test_config_preserves_auth_origin_host_and_upgrade(self):
        conf=p.config(ADDRESS).decode()
        for value in (f"listen {ADDRESS}:8443 ssl;", "proxy_pass http://127.0.0.1:8088;",
                      "proxy_set_header Host $http_host;", "proxy_set_header Origin $http_origin;",
                      "proxy_set_header Authorization $http_authorization;",
                      "proxy_set_header X-Forwarded-Proto https;", "proxy_set_header Upgrade $http_upgrade;",
                      'proxy_set_header X-XCache-Relay "";','proxy_set_header X-XCache-Operator "";',
                      "ssl_protocols TLSv1.2 TLSv1.3;", 'return 421;'):
            self.assertIn(value,conf)
        self.assertNotIn("listen 443",conf)
        self.assertNotIn("listen 80;",conf)

    def test_locked_down_container(self):
        opt=p.container_options(DIR)
        for value in ("--read-only","--cap-drop","ALL","101:101","no-new-privileges:true",
                      "128m","--entrypoint","/usr/sbin/nginx","--pids-limit","32"):
            self.assertIn(value,opt)
        self.assertNotIn("--privileged",opt)
        self.assertNotIn("/var/run/docker.sock",opt)

    def test_tls_health_must_be_https_auth_required(self):
        calls=[]
        def runner(argv, timeout=30):
            calls.append(argv)
            return result(b"200" if argv[-1].endswith("/health") else b"401")
        p.verify_health(DIR,ADDRESS,"selfsigned",runner)
        self.assertEqual(len(calls),4)
        for argv in calls:
            self.assertIn("--cacert",argv)
            self.assertNotIn("-k",argv)
            self.assertTrue(argv[-1].startswith("https://"+ADDRESS+":8443"))
        with self.assertRaises(p.Failure):
            p.verify_health(DIR,ADDRESS,"selfsigned",lambda *a,**kw:result(b"200"))

    def test_branded_login_public_root_does_not_weaken_api_guard(self):
        for login_code in (b"200", b"302", b"401"):
            def runner(argv, **kwargs):
                url=argv[-1]
                if url.endswith("/health"):
                    return result(b"200")
                if url.endswith(":8443/"):
                    return result(login_code)
                return result(b"401")
            p.verify_health(DIR,ADDRESS,"selfsigned",runner)
        for unprotected in ("/api/kpi","/api/appliance/status"):
            def runner(argv, **kwargs):
                url=argv[-1]
                return result(b"200" if url.endswith(("/health",":8443/",unprotected)) else b"401")
            with self.assertRaises(p.Failure):
                p.verify_health(DIR,ADDRESS,"selfsigned",runner)

    def test_tls_verifies_key_match_expiry_ip(self):
        calls=[]
        def runner(argv,**kw):
            calls.append(argv)
            return result(b"publickey" if "-pubkey" in argv or "-pubout" in argv else b"")
        p.verify_tls(DIR,ADDRESS,"selfsigned",runner)
        self.assertTrue(any("-checkend" in a for a in calls))
        self.assertTrue(any("-verify_ip" in a and ADDRESS in a for a in calls))
        with self.assertRaises(p.Failure):
            p.verify_tls(DIR,ADDRESS,"selfsigned",
                         lambda a,**kw:result(b"x" if "-pubkey" in a else b"y"))

    @unittest.skipUnless(Path(p.OPENSSL).is_file(), "OpenSSL not installed")
    def test_real_openssl_ip_san_leaf_fixture(self):
        with tempfile.TemporaryDirectory() as dest:
            d=Path(dest)
            p.ssl("req","-new","-x509","-newkey","rsa:2048","-nodes","-days","30",
                  "-subj","/CN=XCache Private Management",
                  "-addext","subjectAltName=IP:"+ADDRESS,
                  "-addext","basicConstraints=critical,CA:FALSE",
                  "-addext","keyUsage=critical,digitalSignature,keyEncipherment",
                  "-addext","extendedKeyUsage=serverAuth",
                  "-out",d/"tls.crt","-keyout",d/"tls.key")
            p.verify_tls(d,ADDRESS,"selfsigned")
            with self.assertRaises(p.Failure):
                p.verify_tls(d,"192.168.10.51","selfsigned")

    def test_exact_live_configuration_is_idempotent(self):
        with tempfile.TemporaryDirectory() as dest:
            root=Path(dest)
            previous=root/"generation-abcdefgh"
            previous.mkdir()
            (previous/"tls.crt").write_bytes(b"fixture certificate")
            (previous/"tls.key").write_bytes(b"fixture key")
            (previous/"nginx.conf").write_bytes(p.config(ADDRESS))
            manifest={"schema":1,"bind":ADDRESS,"tls":"selfsigned","image":IMAGE,
                      "config_sha256":p.digest(previous/"nginx.conf"),
                      "certificate_sha256":p.digest(previous/"tls.crt"),"trust_sha256":None}
            (previous/"manifest.json").write_text(json.dumps(manifest))
            old={"Image":IMAGE, "State":{"Running":True},
                 "Config":{"Labels":{p.LABEL:"1",p.GEN_LABEL:previous.name}}}
            with patch.object(p,"ROOT",root), patch.object(p,"safe_directory"), \
                 patch.object(p,"validate_bind", return_value=ADDRESS), \
                 patch.object(p,"frontend_image", return_value=IMAGE), \
                 patch.object(p,"inspect",side_effect=lambda name,runner:old if name==p.NAME else None), \
                 patch.object(p,"read_root_file",side_effect=lambda path,**kw:path.read_bytes()), \
                 patch.object(p.os,"chown"),patch.object(p.os,"fchown"), \
                 patch.object(p,"verify_tls"),patch.object(p,"verify_health") as health, \
                 patch.object(p,"activate") as activate,redirect_stdout(StringIO()):
                p.install(ADDRESS,"selfsigned")
            self.assertEqual(list(root.iterdir()),[previous])
            activate.assert_not_called()
            health.assert_called_once()

    def test_rollback_restores_existing_managed_proxy(self):
        old={"Id":"old","State":{"Running":True},"Config":{"Labels":{
            p.LABEL:"1",p.GEN_LABEL:"generation-12345678"}}}
        new={"Id":"new","State":{"Running":True},"Config":{"Labels":{
            p.LABEL:"1",p.GEN_LABEL:DIR.name}}}
        containers={p.NAME:old}
        calls=[]
        def runner(argv,timeout=30,check=True):
            cmd=argv[1:]
            calls.append(cmd)
            if cmd[:2]==("container","inspect"):
                d=containers.get(cmd[2])
                return result(json.dumps([d]).encode()) if d else result(stderr=b"No such container",returncode=1)
            if cmd[0]=="rename":
                containers[cmd[2]]=containers.pop(cmd[1])
            elif cmd[:2]==("run","-d"):
                containers[p.NAME]=new
            elif cmd[:2]==("rm","-f"):
                containers.pop(cmd[2])
            return result()
        def bad_health(*args):
            raise p.Failure("health failed")
        with self.assertRaisesRegex(p.Failure,"previous proxy state restored"):
            p.activate(DIR,ADDRESS,IMAGE,"selfsigned",runner=runner,health=bad_health)
        self.assertEqual(containers,{p.NAME:old})
        self.assertIn(("start",p.NAME),calls)
        self.assertNotIn(("rm",p.ROLLBACK),calls)

    def test_unmanaged_and_rollback_refused_without_actions(self):
        for existing in (p.NAME,p.ROLLBACK):
            calls=[]
            def runner(argv,**kwargs):
                calls.append(argv)
                if argv[-1]==existing:
                    return result(json.dumps([{"Config":{"Labels":{}}}]).encode())
                return result(stderr=b"No such container",returncode=1)
            with self.assertRaises(p.Failure):
                p.activate(DIR,ADDRESS,IMAGE,"selfsigned",runner=runner)
            self.assertTrue(all(call[1:3]==("container","inspect") for call in calls))

    def test_activation_success_only_removes_rollback_after_health(self):
        old={"Id":"old","State":{"Running":False},"Config":{"Labels":{
            p.LABEL:"1",p.GEN_LABEL:"generation-12345678"}}}
        new={"Id":"new","State":{"Running":True},"Config":{"Labels":{
            p.LABEL:"1",p.GEN_LABEL:DIR.name}}}
        containers={p.NAME:old}
        events=[]
        def runner(argv,**kwargs):
            cmd=argv[1:]; events.append(cmd)
            if cmd[:2]==("container","inspect"):
                item=containers.get(cmd[2])
                return result(json.dumps([item]).encode()) if item else result(stderr=b"No such container",returncode=1)
            if cmd[0]=="rename":
                containers[cmd[2]]=containers.pop(cmd[1])
            elif cmd[:2]==("run","-d"):
                self.assertIn(IMAGE,cmd)
                containers[p.NAME]=new
            elif cmd==("rm",p.ROLLBACK):
                containers.pop(p.ROLLBACK)
            return result()
        def health(*args):
            self.assertIn(p.ROLLBACK,containers)
            events.append(("health",))
        self.assertTrue(p.activate(DIR,ADDRESS,IMAGE,"selfsigned",runner=runner,health=health))
        self.assertEqual(containers,{p.NAME:new})
        self.assertLess(events.index(("health",)),events.index(("rm",p.ROLLBACK)))


if __name__=="__main__":
    unittest.main()
