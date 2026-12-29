"""Isolated root-console web setup HTTP contract; no real privileged operations."""
import http.client
from http.server import HTTPServer
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import threading
import unittest

loader=importlib.machinery.SourceFileLoader("setup",str(Path(__file__).resolve().parents[1]/"xcache-initial-setup"))
spec=importlib.util.spec_from_loader(loader.name,loader)
setup=importlib.util.module_from_spec(spec);loader.exec_module(setup)
NEW="fixture-new-Password-12345"

class SetupTests(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.now=100
        self.gate=setup.Setup(lambda d,**kw:self.calls.append((d,kw)),clock=lambda:self.now)
        self.server=HTTPServer(("127.0.0.1",0),setup.Handler)
        self.server.authority=f"127.0.0.1:{self.server.server_port}"
        self.server.gate=self.gate
        self.server.html=b"<html>Initial setup</html>";self.server.css=b""
        self.worker=threading.Thread(target=self.server.serve_forever,daemon=True);self.worker.start()
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.worker.join()
    def req(self,method,path,body=None,cookie=None,host=None,origin=None):
        host=host or self.server.authority
        h={"Host":host,"Origin":origin or "http://"+host}
        if cookie:h["Cookie"]=cookie
        if body is not None:h["Content-Type"]="application/json"
        conn=http.client.HTTPConnection("127.0.0.1",self.server.server_port,timeout=2)
        conn.request(method,path,json.dumps(body) if body is not None else None,h)
        r=conn.getresponse();out=(r.status,dict(r.getheaders()),r.read());conn.close();return out
    def login(self,proof=None):
        return self.req("POST","/setup/login",{"username":"admin","password":"xcache","proof":proof or self.gate.proof})
    def test_graphical_setup_session_is_scoped_single_use_and_strong(self):
        self.assertEqual(self.req("GET","/")[0],200)
        self.assertEqual(self.login("not-the-console-code")[0],403)
        self.assertEqual(self.req("POST","/setup/change",{"new_password":NEW,"repeat_password":NEW})[0],403)
        code,headers,_=self.login()
        self.assertEqual(code,200)
        cookie=headers["Set-Cookie"]
        self.assertTrue(cookie.startswith("xcache_setup="))
        self.assertIn("HttpOnly",cookie);self.assertIn("SameSite=Strict",cookie)
        self.assertNotIn("xcache_session",cookie)
        token=cookie.split(";",1)[0]
        self.assertEqual(json.loads(self.req("GET","/setup/state",cookie=token)[2])["authorized"],True)
        self.assertEqual(self.req("GET","/api/kpi",cookie=token)[0],404)
        self.assertEqual(self.req("GET","/api/live",cookie=token)[0],404)
        self.assertEqual(self.req("POST","/setup/change",{"new_password":"short","repeat_password":"short"},cookie=token)[0],400)
        self.assertEqual(self.req("POST","/setup/change",{"new_password":NEW,"repeat_password":NEW},cookie=token)[0],200)
        self.assertEqual(self.calls,[({"current_password":"xcache","new_password":NEW},{"initial_setup":True})])
        self.assertTrue(self.gate.finished and self.gate.succeeded)
        self.assertEqual(self.req("POST","/setup/change",{"new_password":NEW,"repeat_password":NEW},cookie=token)[0],403)
    def test_wrong_host_origin_and_expired_code(self):
        payload={"username":"admin","password":"xcache","proof":self.gate.proof}
        self.assertEqual(self.req("POST","/setup/login",payload,host="public.example")[0],403)
        self.assertEqual(self.req("POST","/setup/login",payload,origin="https://public.example")[0],403)
        self.now+=setup.LIFETIME+1
        self.assertEqual(self.login()[0],403)
        self.assertEqual(self.calls,[])
    def test_failure_consumes_session(self):
        def fail(*a,**kw):raise RuntimeError("sensitive exception")
        self.gate.rotate=fail
        _,headers,_=self.login()
        token=headers["Set-Cookie"].split(";",1)[0]
        code,_,body=self.req("POST","/setup/change",{"new_password":NEW,"repeat_password":NEW},cookie=token)
        self.assertEqual(code,503)
        self.assertNotIn(b"sensitive",body)
        self.assertTrue(self.gate.finished)
        self.assertFalse(self.gate.succeeded)

if __name__=="__main__":
    unittest.main()
