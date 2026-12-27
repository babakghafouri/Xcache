from backend.device_selection import primary_uplink, cache_mount_identity, default_route_candidates
from backend.network import NetworkSampler
from backend.storage import StorageSampler, parse_diskstats


def route(iface, metric=100, flags="0003", destination="00000000", mask="00000000"):
    return f"{iface}\t{destination}\t0100000A\t{flags}\t0\t0\t{metric}\t{mask}\t0\t0\t0"


def route6(iface, metric=100, flags="00000003"):
    return f"{'0'*32} 00 {'0'*32} 00 {'0'*32} {metric:08x} 00000000 00000000 {flags} {iface}"


def test_primary_default_not_busy_virtual_or_secondary():
    counters={"ens192":(1,2),"vethabc":(99999,99999),"docker0":(999,999),"lo":(1,1),"eth2":(20,30)}
    assert primary_uplink("\n".join([route("eth2",400),route("ens192",100)]),None,counters)==("ens192","","IPv4 default route")
    assert primary_uplink(route("vethabc",1)+"\n"+route("ens192",100),None,counters)[0] is None
    assert primary_uplink(route("docker0",1),None,counters)[0] is None
    assert primary_uplink(route("lo",1),None,counters)[0] is None
    assert primary_uplink(route("eth7",100),None,counters)[0] is None


def test_primary_equal_metric_and_dual_stack_conflict_are_unknown():
    counters={"ens192":(10,20),"eth2":(40,50)}
    assert primary_uplink(route("ens192")+ "\n"+route("eth2"),None,counters)[0] is None
    assert primary_uplink(route("ens192"),route6("eth2"),counters)[0] is None
    assert primary_uplink(route("ens192"),route6("ens192"),counters)==("ens192","","IPv4 and IPv6 default routes")
    assert primary_uplink("",route6("eth2"),counters)==("eth2","","IPv6 default route")
    assert primary_uplink(None,None,counters)[0] is None


def test_primary_bond_vlan_and_nondefault_rejected_route():
    counters={"bond0.10":(10,20),"br-123":(100,200),"tap0":(50,60)}
    v4="\n".join([route("br-123",1,flags="0201"),route("tap0",1,destination="01000000"),route("bond0.10",100)])
    assert primary_uplink(v4,route6("lo",1,flags="00200200"),counters)[0]=="bond0.10"
    assert default_route_candidates("invalid") == set()


def test_primary_history_only_for_current_route_and_clears_on_reset():
    clock=[10.0]
    sampler=NetworkSampler(clock=lambda:clock[0])
    sampler.sample({"eth0":(10,20),"veth1":(500,500)},10,"a","eth0","","IPv4 default route")
    clock[0]=11
    sampler.sample({"eth0":(20,40),"veth1":(5000,5000)},11,"b","eth0","","IPv4 default route")
    data=sampler.appliance_snapshot()
    assert data["interfaces"]==["eth0"] and data["points"]==[{"ts":"b","rx_bps":80,"tx_bps":160}]
    epoch=data["selection_epoch"]
    clock[0]=12
    sampler.sample({"eth0":(30,60),"eth1":(50,50)},12,"c","eth1","","IPv4 default route")
    data=sampler.appliance_snapshot()
    assert data["interface"]=="eth1" and data["points"]==[] and data["selection_epoch"]>epoch
    clock[0]=13
    sampler.sample({"eth1":(60,70)},13,"d","eth1","","IPv4 default route")
    assert sampler.appliance_snapshot()["points"]==[{"ts":"d","rx_bps":80,"tx_bps":160}]
    clock[0]=14
    sampler.sample({"eth1":(1,2)},14,"e","eth1","","IPv4 default route")
    assert sampler.appliance_snapshot()["points"]==[]
    clock[0]=20
    assert not sampler.appliance_snapshot()["available"] and not sampler.appliance_snapshot()["interfaces"]


ROOT="44 1 8:0 / / rw - ext4 /dev/sda rw"
CACHE="69 44 8:16 / /mnt/cache rw,noatime - xfs /dev/sdb rw"
MOUNTS=ROOT+"\n"+CACHE


def test_mount_exact_device_deepest_prefix_and_escape():
    assert cache_mount_identity("/mnt/cache/.probe",(8,16),MOUNTS)==((8,16,69),"")
    assert cache_mount_identity("/mnt/cache-extra/.probe",(8,16),MOUNTS)[0] is None
    escaped=ROOT+"\n"+r"70 44 253:0 / /mnt/cache\040data rw - xfs /dev/mapper/cache rw"
    assert cache_mount_identity("/mnt/cache data/.probe",(253,0),escaped)[0]==(253,0,70)
    nested=MOUNTS+"\n70 69 253:0 / /mnt/cache/objects rw - xfs /dev/mapper/cache rw"
    assert cache_mount_identity("/mnt/cache/objects/.probe",(253,0),nested)[0]==(253,0,70)


def test_mount_root_sharing_ambiguity_mismatch_unknown():
    assert cache_mount_identity("/tmp/cache",(8,0),MOUNTS)[0] is None
    assert cache_mount_identity("/mnt/cache/.probe",(8,0),MOUNTS)[0] is None
    assert cache_mount_identity("/mnt/cache/.probe",(8,16),CACHE)[0] is None
    ambiguous=MOUNTS+"\n71 44 8:32 / /mnt/cache rw - xfs /dev/sdc rw"
    assert cache_mount_identity("/mnt/cache/.probe",(8,16),ambiguous)[0] is None
    multi=ROOT+"\n72 44 0:44 / /mnt/cache rw - btrfs /dev/sdb rw"
    assert cache_mount_identity("/mnt/cache/.probe",(0,44),multi)[0] is None
    assert cache_mount_identity("relative/path",(8,16),MOUNTS)[0] is None


def disk(name,major,minor,reads,sectors):
    return f"{major} {minor} {name} {reads} 0 {sectors} 0 {reads} 0 {sectors} 0 0 0 0"


def test_storage_exact_mounted_identity_not_root_and_no_aggregate():
    clock=[10.]
    s=StorageSampler(clock=lambda:clock[0])
    def sample(t,stamp,n,identity=(253,0,69)):
        clock[0]=t
        counters=parse_diskstats("\n".join([disk("sda",8,0,100*n,1000*n),disk("sdb",8,16,50*n,500*n),disk("dm-0",253,0,n,2*n)]))
        s.sample(counters,t,stamp,identity,"")
    sample(10,"a",1);sample(11,"b",2)
    data=s.appliance_snapshot()
    assert data["device"]=="dm-0" and len(data["devices"])==1
    assert data["current"]["read_bps"]==1024 and data["current"]["write_bps"]==1024
    epoch=data["selection_epoch"]
    sample(12,"c",3,(8,16,71))
    data=s.appliance_snapshot()
    assert data["device"]=="sdb" and data["points"]==[] and data["selection_epoch"]>epoch
    sample(13,"d",4,(8,16,71))
    assert s.appliance_snapshot()["current"]["read_bps"]==256000
    sample(14,"e",5,None)
    assert not s.appliance_snapshot()["available"] and not s.appliance_snapshot()["devices"]


def test_integrated_sampler_reads_explicit_host_route_file(tmp_path):
    now=[10.]
    net=tmp_path/"dev";r=tmp_path/"route"
    net.write_text("eth0: 10 0 0 0 0 0 0 0 20 0 0 0 0 0 0 0\nveth1: 100 0 0 0 0 0 0 0 100 0 0 0 0 0 0 0")
    r.write_text(route("eth0"))
    sampler=NetworkSampler(str(net),clock=lambda:now[0])
    sampler.read()
    assert sampler.appliance_snapshot()["interface"]=="eth0"
    r.unlink();now[0]=11;sampler.read()
    assert not sampler.appliance_snapshot()["available"]
    assert sampler.snapshot()["available"]  # generic Overview remains useful


def test_storage_missing_mount_metadata_has_no_device_fallback(tmp_path):
    path=tmp_path/"diskstats";path.write_text(disk("sda",8,0,100,1000))
    s=StorageSampler(path,cache_mount=lambda:(None,"Missing verified mount"))
    s.read()
    assert s.snapshot()["available"]
    data=s.appliance_snapshot()
    assert not data["available"] and data["device"]=="" and data["error"]=="Missing verified mount"
