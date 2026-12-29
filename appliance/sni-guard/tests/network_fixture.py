#!/usr/bin/python3
"""CI-only actual nftables host and dedicated bridge network namespace rehearsal."""
import contextlib
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import time

loader=importlib.machinery.SourceFileLoader("guard_fixture",str(Path(__file__).parents[1]/"xcache-sni-guard"))
spec=importlib.util.spec_from_loader(loader.name,loader)
g=importlib.util.module_from_spec(spec);loader.exec_module(g)
if os.geteuid()!=0 or os.environ.get("GITHUB_ACTIONS")!="true":
    raise SystemExit("Refusing: ephemeral GitHub Actions runner root fixture only.")

IP="/usr/sbin/ip"
NFT="/usr/sbin/nft"
PY=sys.executable
suffix=str(os.getpid())[-5:]
guard="xcsnig"+suffix
remote="xcsnir"+suffix
cache="xcsnic"+suffix
other="xcsnio"+suffix
bridge="br-123456789abc"
names=[]
processes=[]


def cmd(*args, data=None, check=True):
    return subprocess.run(args,input=data,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=check,
                          timeout=15)


def ns(name,*args,data=None,check=True):
    return cmd(IP,"netns","exec",name,*args,data=data,check=check)


def addr(name, iface, value):
    argv=[IP,"addr","add",value,"dev",iface]
    if ":" in value:
        argv.append("nodad")
    ns(name,*argv)


def connect(name,address,port,expected):
    # This fixture has no external route: public aliases are synthetic
    # addresses assigned to the isolated remote namespace.
    script="import socket,sys; s=socket.create_connection((sys.argv[1],int(sys.argv[2])), 1.0); s.close()"
    result=ns(name,PY,"-c",script,address,str(port),check=False)
    if (result.returncode==0)!=expected:
        raise AssertionError(f"Unexpected TCP connectivity {name} -> {address}:{port}: {result.stderr[:200]}")


def listener(name,address,port):
    script="""import socket,sys
address, port=sys.argv[1],int(sys.argv[2])
s=socket.socket(socket.AF_INET6 if ':' in address else socket.AF_INET,socket.SOCK_STREAM)
s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
if ':' in address:s.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,1)
s.bind((address,port));s.listen(16)
while True:
 c,_=s.accept();c.close()
"""
    p=subprocess.Popen((IP,"netns","exec",name,PY,"-u","-c",script,address,str(port)),
                       stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    processes.append(p)
    return p


def nft_runner(args,data=None):
    r=ns(guard,NFT,*args,data=data,check=False)
    if r.returncode:
        raise g.GuardError("nft fixture failed: "+r.stderr)
    return r.stdout


def pair(a,an,b,bn):
    # Create one veth pair in the initial namespace, then move both links.
    cmd(IP,"link","add",an,"type","veth","peer","name",bn)
    cmd(IP,"link","set",an,"netns",a)
    cmd(IP,"link","set",bn,"netns",b)
    ns(a,IP,"link","set",an,"up")
    ns(b,IP,"link","set",bn,"up")


def cleanup():
    for process in processes:
        process.terminate()
    for process in processes:
        try:process.wait(timeout=2)
        except subprocess.TimeoutExpired:process.kill();process.wait()
    for name in reversed(names):
        cmd(IP,"netns","delete",name,check=False)


try:
    for name in (guard,remote,cache,other):
        result=cmd(IP,"netns","add",name,check=False)
        if result.returncode:
            if not names:
                print("::warning::Network namespace unavailable; actual nft packet rehearsal not executed.")
                raise SystemExit(0)
            raise RuntimeError(result.stderr)
        names.append(name)
        ns(name,IP,"link","set","lo","up")
    # Guard <-> isolated remote endpoint. No link to host/external internet.
    ga="xga"+suffix; ra="xra"+suffix
    pair(guard,ga,remote,ra)
    addr(guard,ga,"10.254.1.1/24");addr(remote,ra,"10.254.1.2/24")
    addr(guard,ga,"fd00:254:1::1/64");addr(remote,ra,"fd00:254:1::2/64")
    addr(remote,ra,"8.8.8.8/32");addr(remote,ra,"2606:4700:4700::1111/128")
    ns(guard,IP,"route","add","8.8.8.8/32","via","10.254.1.2")
    ns(guard,IP,"-6","route","add","2606:4700:4700::1111/128","via","fd00:254:1::2")
    for address in ("0.0.0.0","::"):
        listener(guard,address,443);listener(guard,address,8088)
        listener(remote,address,443);listener(remote,address,8443)
    time.sleep(.2)
    if any(p.poll() is not None for p in processes):
        raise RuntimeError("Fixture listener failed to start.")
    sentinel='table inet fixture_other {\n chain unrelated {\n type filter hook input priority 5; policy accept;\n }\n}\n'
    nft_runner(("-f","-"),sentinel)
    alias=g.aliases_from({"schema":1,"public_nat_aliases":["8.8.8.8","2606:4700:4700::1111"]})
    for address in ("10.254.1.1","fd00:254:1::1","8.8.8.8","2606:4700:4700::1111"):
        connect(guard,address,443,True)
    result=g.apply(alias,nft_runner,scope=g.host_scope())
    assert result["changed"]
    for address in ("127.0.0.1","::1","10.254.1.1","fd00:254:1::1","8.8.8.8","2606:4700:4700::1111"):
        connect(guard,address,443,False)
    for address in ("127.0.0.1","::1","10.254.1.1"):
        connect(guard,address,8088,True)
    for address in ("10.254.1.2","fd00:254:1::2"):
        connect(guard,address,443,True)
    connect(guard,"8.8.8.8",8443,True)
    connect(remote,"10.254.1.1",443,True)
    addr(guard,ga,"10.254.1.3/32")
    connect(guard,"10.254.1.3",443,False)  # dynamic new local interface address
    assert not g.apply(alias,nft_runner,scope=g.host_scope())["changed"]
    assert g.verified_table(g.read_table(nft_runner))["counters"][g.RULES[0]]["packets"]>0
    assert g.remove(nft_runner)
    connect(guard,"10.254.1.1",443,True)
    connect(guard,"8.8.8.8",443,True)
    print("Verified actual IPv4/IPv6 host local+NAT loop rejection, dynamic local address, unrelated HTTPS/inbound/8088 unchanged.")

    # Separate dedicated bridge, cache and unrelated source are distinct.
    ns(guard,IP,"link","add",bridge,"type","bridge")
    ns(guard,IP,"link","set",bridge,"up")
    addr(guard,bridge,"10.254.2.1/24");addr(guard,bridge,"fd00:254:2::1/64")
    for client, stem, v4, v6 in ((cache,"c","10.254.2.2","fd00:254:2::2"),(other,"o","10.254.2.3","fd00:254:2::3")):
        gi="xg"+stem+suffix; ci="x"+stem+"i"+suffix
        pair(guard,gi,client,ci)
        ns(guard,IP,"link","set",gi,"master",bridge)
        addr(client,ci,v4+"/24");addr(client,ci,v6+"/64")
        ns(client,IP,"route","add","default","via","10.254.2.1")
        ns(client,IP,"-6","route","add","default","via","fd00:254:2::1")
    ns(guard,"/usr/sbin/sysctl","-qw","net.ipv4.ip_forward=1")
    ns(guard,"/usr/sbin/sysctl","-qw","net.ipv6.conf.all.forwarding=1")
    ns(remote,IP,"route","add","10.254.2.0/24","via","10.254.1.1")
    ns(remote,IP,"-6","route","add","fd00:254:2::/64","via","fd00:254:1::1")
    # Simulate Docker's published-port destination NAT on the bridge source.
    dnat=f'table ip fixture_dnat {{\n chain prerouting {{\n type nat hook prerouting priority dstnat; policy accept;\n iifname "{bridge}" ip daddr 10.254.1.1 tcp dport 443 dnat to 10.254.1.2:443\n }}\n}}\n'
    nft_runner(("-f","-"),dnat)
    connect(cache,"10.254.1.1",443,True)  # real DNAT path before guard
    connect(cache,"8.8.8.8",443,True)
    scope=g.bridge_scope(bridge,{4:"10.254.2.2/32",6:"fd00:254:2::2/128"})
    assert g.apply(alias,nft_runner,scope=scope)["changed"]
    for address in ("10.254.1.1","10.254.2.1","8.8.8.8","fd00:254:1::1","2606:4700:4700::1111"):
        connect(cache,address,443,False)
    for address in ("10.254.1.2","fd00:254:1::2"):
        connect(cache,address,443,True)
    connect(cache,"10.254.2.1",8088,True)
    connect(other,"10.254.1.1",443,True)  # unrelated source on same bridge not filtered
    connect(other,"8.8.8.8",443,True)
    connect(remote,"10.254.1.1",443,True)
    state=g.verified_table(g.read_table(nft_runner))
    assert state["scope"]==scope
    assert state["counters"][g.bridge_rule_comment(4,"local")]["packets"]>0

    # Post-start namespace-local guard on a pinned actual namespace FD:
    # these local connections never traverse the host bridge prerouting.
    cache_listener=listener(cache,"0.0.0.0",443)
    listener(cache,"::",443)
    time.sleep(.2)
    for address in ("127.0.0.1","::1","10.254.2.2","fd00:254:2::2"):
        connect(cache,address,443,True)
    fd=os.open(f"/proc/{cache_listener.pid}/ns/net",os.O_RDONLY)
    try:
        assert os.fstat(fd).st_ino != os.stat("/proc/self/ns/net").st_ino
        @contextlib.contextmanager
        def pinned(_):
            yield g.namespace_runner(fd)
        local=g.namespace_guard(scope,"apply",namespace=pinned)
        assert local["required"] and local["changed"]
        for address in ("127.0.0.1","::1","10.254.2.2","fd00:254:2::2"):
            connect(cache,address,443,False)
        connect(cache,"10.254.1.2",443,True)
        connect(cache,"10.254.2.1",8088,True)
        connect(other,"10.254.1.1",443,True)
        assert g.namespace_guard(scope,"status",namespace=pinned)["verified"]
        assert g.remove(g.namespace_runner(fd))
        connect(cache,"127.0.0.1",443,True)
    finally:
        os.close(fd)
    print("Verified actual pinned namespace-local IPv4/IPv6 loopback and own-endpoint rejection via host nsenter.")
    assert g.remove(nft_runner)
    connect(cache,"10.254.1.1",443,True)
    assert "fixture_other" in nft_runner(("-j","list","tables"))
    assert "fixture_dnat" in nft_runner(("-j","list","tables"))
    print("Verified actual pre-DNAT bridge source guard prevents local/NAT loops, preserves unrelated Docker source and remote HTTPS/inbound/8088.")
finally:
    cleanup()
