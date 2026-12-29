#!/usr/bin/env python3
"""Disposable browser fixture for the actual local graphical setup page."""
import importlib.machinery
import importlib.util
from http.server import HTTPServer
from pathlib import Path

root=Path(__file__).resolve().parents[2]
loader=importlib.machinery.SourceFileLoader("setup_fixture",str(root/"appliance/console/xcache-initial-setup"))
spec=importlib.util.spec_from_loader(loader.name,loader)
setup=importlib.util.module_from_spec(spec);loader.exec_module(setup)
# The real command uses checked root-owned assets and audited root rotator.
# This CI fixture renders the same assets but never executes privileged commands.
setup.ASSETS=root/"analytics/frontend/public"
setup.trusted_asset=lambda p:p.read_bytes()
html,css=setup.pages()
def rotate(data,initial_setup=False):
    assert initial_setup and data=={"current_password":"xcache","new_password":"fixture-strong-Password_123"}
gate=setup.Setup(rotate)
with HTTPServer(("127.0.0.1",0),setup.Handler) as server:
    server.authority=f"127.0.0.1:{server.server_port}"
    server.html,server.css,server.gate=html,css,gate
    server.timeout=1
    print(f"http://{server.authority}/#{gate.proof}",flush=True)
    while gate.open():
        server.handle_request()
raise SystemExit(0 if gate.succeeded else 1)
