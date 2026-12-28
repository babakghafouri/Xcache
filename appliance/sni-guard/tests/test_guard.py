import contextlib
import importlib.machinery
import importlib.util
import ipaddress
import json
from pathlib import Path
import unittest

loader = importlib.machinery.SourceFileLoader("guard", str(Path(__file__).parents[1] / "xcache-sni-guard"))
spec = importlib.util.spec_from_loader(loader.name, loader)
g = importlib.util.module_from_spec(spec)
loader.exec_module(g)
ALIASES = g.aliases_from({"schema": 1, "public_nat_aliases": ["8.8.8.8", "2606:4700:4700::1111"]})
BRIDGE = "br-123456789abc"
NETWORK_ID = "123456789abc" + "0"*52
CONTAINER_ID = "c"*64


def match(left, right):
    return {"match": {"op": "==", "left": left, "right": right}}


def payload(protocol, field):
    return {"payload":{"protocol":protocol,"field":field}}


def nft_items(aliases, scope):
    chain = "output" if scope["mode"] == "host" else "prerouting"
    data = [{"table":{"family":"inet","name":g.TABLE}},
            {"chain":{"family":"inet","table":g.TABLE,"name":chain,"type":"filter","hook":chain,
                      "prio":g.PRIORITY if chain=="output" else g.BRIDGE_PRIORITY,"policy":"accept"}}]
    split = g.split_aliases(aliases)
    for name in ("nat4","nat6"):
        data.append({"set":{"family":"inet","table":g.TABLE,"name":name,
                            "type":g.SET_TYPES[name],"elem":split[name]}})
    tcp = match(payload("tcp","dport"),443)
    local = match({"fib":{"result":"type","flags":["daddr"]}},"local")
    def add(expr, comment, bridge):
        expr += [{"counter":{"packets":1,"bytes":60}},{"drop":None} if bridge else {"reject":{"type":"tcp reset"}}]
        data.append({"rule":{"family":"inet","table":g.TABLE,"chain":chain,"comment":comment,"expr":expr}})
    if chain == "output":
        for target, comment in zip(("local","nat4","nat6"),g.RULES):
            dest = local if target=="local" else match(payload("ip" if target=="nat4" else "ip6","daddr"),"@"+target)
            add([tcp,dest],comment,False)
    else:
        for version, value in scope["sources"].items():
            proto = "ip" if version==4 else "ip6"
            network = ipaddress.ip_network(value)
            source = (str(network.network_address) if network.prefixlen==network.max_prefixlen
                      else {"prefix":{"addr":str(network.network_address),"len":network.prefixlen}})
            prefix = [match({"meta":{"key":"iifname"}},scope["bridge"]),
                      match(payload(proto,"saddr"),source),tcp]
            add(prefix+[local],g.bridge_rule_comment(version,"local"),True)
            add(prefix+[match(payload(proto,"daddr"),f"@nat{version}")],g.bridge_rule_comment(version,"NAT"),True)
    return data


class FakeNft:
    def __init__(self, items=None, transition=None):
        self.items = items
        self.transition = transition
        self.batches = []
    def __call__(self,args,data=None):
        if args == ("-j","list","tables"):
            return json.dumps({"nftables":[{"table":{"family":"inet","name":"unrelated"}},
                *([{"table":{"family":"inet","name":g.TABLE}}] if self.items else [])]})
        if args == ("-j","list","table","inet",g.TABLE):
            return json.dumps({"nftables":self.items})
        if args == ("-c","-f","-"):
            self.batches.append(("check",data))
            return ""
        if args == ("-f","-"):
            self.batches.append(("apply",data))
            if self.transition:
                self.items = self.transition(data)
            return ""
        raise AssertionError(args)


class GuardTests(unittest.TestCase):
    def test_exact_public_alias_validation(self):
        for alias in ("8.8.8.8/32","0.0.0.0","127.0.0.1","192.168.1.1","::1",
                      "example.com","ff02::1","8.8.8.8; flush ruleset","fe80::1%eth0"):
            with self.assertRaises((g.GuardError,ValueError)):
                g.aliases_from({"schema":1,"public_nat_aliases":[alias]})
        with self.assertRaises(g.GuardError):
            g.aliases_from({"schema":1,"public_nat_aliases":["8.8.8.8","8.8.8.8"]})

    def test_host_rules_narrow_and_bridge_rules_pre_dnat(self):
        host = g.table_text(ALIASES)
        self.assertIn("hook output priority -5; policy accept",host)
        self.assertIn("tcp dport 443 fib daddr type local",host)
        self.assertNotIn("flush ruleset",host)
        self.assertNotIn("8088",host)
        self.assertNotIn("hook input",host)
        scope = g.bridge_scope(BRIDGE,{4:"172.19.0.2/32",6:"fd00:1::2/128"})
        bridge = g.table_text(ALIASES,scope)
        self.assertIn("hook prerouting priority -110; policy accept",bridge)
        self.assertIn(f'iifname "{BRIDGE}" ip saddr 172.19.0.2 tcp dport 443 fib daddr type local',bridge)
        self.assertIn(f'iifname "{BRIDGE}" ip6 saddr fd00:1::2 tcp dport 443 ip6 daddr @nat6',bridge)
        self.assertNotIn("hook output",bridge)
        self.assertNotIn("reject",bridge)

    def test_exact_host_and_bridge_readback(self):
        for scope in (g.host_scope(),g.bridge_scope(BRIDGE,{4:"172.19.0.0/16",6:"fd00:1::2/128"})):
            state=g.verified_table(nft_items(ALIASES,scope))
            self.assertEqual(state["scope"],scope)
            self.assertEqual(state["aliases"],ALIASES)
            self.assertTrue(state["counters"])

    def test_unmanaged_table_collision_and_drift_refused(self):
        items=nft_items(ALIASES,g.host_scope())
        items[-1]["rule"]["expr"][0]["match"]["right"]=8443
        nft=FakeNft(items)
        with self.assertRaises(g.GuardError):
            g.apply(ALIASES,nft)
        self.assertEqual(nft.batches,[])
        items=nft_items(ALIASES,g.host_scope())
        items.append({"chain":{"name":"unmanaged"}})
        with self.assertRaises(g.GuardError):
            g.remove(FakeNft(items))

    def test_idempotent_no_replace_or_counter_reset(self):
        nft=FakeNft(nft_items(ALIASES,g.host_scope()))
        self.assertFalse(g.apply(ALIASES,nft)["changed"])
        self.assertEqual(nft.batches,[])

    def test_atomic_replacement_and_removal_only_named_table(self):
        old=()
        scope=g.host_scope()
        nft=FakeNft(nft_items(old,scope),lambda batch:nft_items(ALIASES,scope) if "table inet "+g.TABLE+" {" in batch else None)
        self.assertTrue(g.apply(ALIASES,nft)["changed"])
        self.assertEqual(nft.batches[0][0],"check")
        self.assertTrue(nft.batches[0][1].startswith(g.delete_text()))
        self.assertNotIn("unrelated",nft.batches[0][1])
        self.assertTrue(g.remove(nft))
        self.assertEqual(nft.batches[-1][1],g.delete_text())

    def test_verify_failure_restores_prior_managed_rule_configuration(self):
        old=()
        scope=g.host_scope()
        def transition(batch):
            if "8.8.8.8" in batch:
                return nft_items((),scope)  # recognizable but incorrect readback
            return nft_items(old,scope)
        nft=FakeNft(nft_items(old,scope),transition)
        with self.assertRaisesRegex(g.GuardError,"previous guard configuration restored"):
            g.apply(ALIASES,nft)
        self.assertEqual(g.verified_table(nft.items)["aliases"],old)
        self.assertEqual([kind for kind,_ in nft.batches],["check","apply","check","apply"])

    def test_namespace_local_guard_never_runs_during_prestart_and_checks_exact_scope(self):
        scope=g.bridge_scope(BRIDGE,{4:"172.19.0.2/32"})
        def forbidden(_):
            raise AssertionError("namespace should not be opened during prepare")
        self.assertTrue(g.namespace_guard(scope,"prepare",namespace=forbidden)["pending"])
        nft=FakeNft(None,lambda batch:nft_items((),g.host_scope()))
        @contextlib.contextmanager
        def pinned(value):
            self.assertEqual(value,scope)
            yield nft
        result=g.namespace_guard(scope,"apply",namespace=pinned)
        self.assertTrue(result["required"])
        self.assertTrue(result["changed"])
        self.assertTrue(g.namespace_guard(scope,"status",namespace=pinned)["verified"])
        self.assertIn("fib daddr type local",nft.batches[0][1])
        self.assertNotIn("8.8.8.8",nft.batches[0][1])

    def test_bridge_discovery_verifies_dedicated_compose_members_and_fallback(self):
        service={"container_name":"lancache","networks":{"default":None},
                 "ports":[{"published":"80","target":80},{"published":"443","target":443}]}
        config={"name":"fixture","services":{"monolithic":service},
                "networks":{"default":{"name":"fixture_default"}}}
        labels={"com.docker.compose.project":"fixture","com.docker.compose.service":"monolithic"}
        container={"Id":CONTAINER_ID,"Config":{"Labels":labels},"State":{"Running":True},
                   "NetworkSettings":{"Networks":{"fixture_default":{"NetworkID":NETWORK_ID,
                                  "IPAddress":"172.19.0.2","GlobalIPv6Address":"fd00:1::2"}}}}
        network={"Name":"fixture_default","Id":NETWORK_ID,"Driver":"bridge","Scope":"local",
                 "Labels":{"com.docker.compose.project":"fixture","com.docker.compose.network":"default"},
                 "Containers":{CONTAINER_ID:{"Name":"lancache"}},
                 "IPAM":{"Config":[{"Subnet":"172.19.0.0/16"},{"Subnet":"fd00:1::/64"}]}}
        interface={"ifname":BRIDGE,"linkinfo":{"info_kind":"bridge"}}
        def command(args,optional=False):
            if "compose" in args:return config
            if "container" in args:return [container]
            if "network" in args:return [network]
            if args[0]==g.IP:return [interface]
            raise AssertionError(args)
        actual=g.discover_scope(command)
        self.assertEqual(actual,g.bridge_scope(BRIDGE,{4:"172.19.0.2/32",6:"fd00:1::2/128"}))
        self.assertEqual(g.discover_scope(command,prestart=True),
                         g.bridge_scope(BRIDGE,{4:"172.19.0.0/16",6:"fd00:1::/64"}))
        container["State"]["Running"]=False
        network["Containers"]={}
        self.assertEqual(g.discover_scope(command),g.bridge_scope(BRIDGE,{4:"172.19.0.0/16",6:"fd00:1::/64"}))
        network["Containers"]={"other":{"Name":"unrelated"}}
        with self.assertRaises(g.GuardError):
            g.discover_scope(command)
        network["Containers"]={}
        interface["linkinfo"]["info_kind"]="dummy"
        with self.assertRaises(g.GuardError):
            g.discover_scope(command)
        service["network_mode"]="host"
        self.assertEqual(g.discover_scope(command),g.host_scope())


if __name__ == "__main__":
    unittest.main()
