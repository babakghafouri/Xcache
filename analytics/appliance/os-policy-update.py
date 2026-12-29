#!/usr/bin/python3
"""Once-enrolled signed Ubuntu routine / separately gated kernel updates.

Fixed systemd units receive one-use activation from xcache-ops state. Native
APT verifies publisher metadata in an isolated workspace; installation only
uses exact verified local .debs with no network, no removal, no auto reboot.
No production setup or activation is performed by this source.
"""
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time
from urllib.parse import urlsplit

spec=importlib.util.spec_from_file_location("xc_reviewed_os",Path(__file__).with_name("os-upgrade.py"))
base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
Refuse=base.Refuse
require=base.require
sha=base.sha
read=base.read
json_read=base.json_read
json_write=base.json_write
write_atomic=base.write_atomic
secure_dir=base.secure_dir
HEX=base.HEX
NAME=base.NAME
VER=base.VER
ARCH=base.ARCH
ENV=base.ENV
STATUS=base.STATUS
MACHINE=base.MACHINE
ROOT=Path("/var/lib/xcache-policy-update")
POLICY=Path("/etc/xcache/os-update-policy.json")
KEYRING=Path("/usr/share/keyrings/ubuntu-archive-keyring.gpg")
ACTIVATION=Path("/var/lib/xcache-ops/os-policy-activation.json")
ACTIVE=ROOT/"active.json"
STATE=ROOT/"status.json"
HELPER="/usr/local/lib/xcache-ops/os-policy-update.py"
ID=re.compile(r"[a-f0-9]{32}\Z")
KIND={"routine","kernel"}
KERNEL=re.compile(r"^(?:linux-(?:image|modules|headers|generic|virtual|lowlatency|hwe|aws|azure|gcp|oracle|oem|restricted|signed|cloud-tools|tools|buildinfo|kvm|rt|raspi)(?:-|$)|(?:bpftool|linux-libc-dev|linux-perf)(?::[a-z0-9-]+)?$|linux-main-modules-(?:zfs|v4l2loopback)-[0-9][A-Za-z0-9.+-]{1,100}(?::[a-z0-9-]+)?$)")
TRUST_PACKAGES={"ubuntu-keyring","debian-archive-keyring"}
VERSIONED_IMAGE=re.compile(r"^linux-image-(?:unsigned-)?([0-9][A-Za-z0-9.+-]{1,100})$")
RELEASE=re.compile(r"[0-9][A-Za-z0-9.+-]{1,100}\Z")
COMPONENTS={"main","restricted","universe","multiverse"}
BOOT=Path("/boot")
MODULES=Path("/lib/modules")
MAX_PACKAGES=1000
MAX_BYTES=12*1024**3

def run(argv, timeout=30, config=None, cwd=None):
    env=dict(ENV)
    if config is not None: env["APT_CONFIG"]=str(config)
    result=subprocess.run(argv,env=env,cwd=cwd,stdin=subprocess.DEVNULL,
                          capture_output=True,text=True,timeout=timeout,check=False)
    if result.returncode:
        # Diagnostic stays private. Dashboard gets only fixed stage and error.
        write_atomic(ROOT/"diagnostic.log",(f"{Path(argv[0]).name} exit={result.returncode}\n"+
            result.stderr[-8192:]+"\n"+result.stdout[-8192:]).encode("utf-8",errors="replace"))
        raise Refuse(f"fixed {Path(argv[0]).name} command failed")
    return result.stdout

def repo_url(value):
    if not isinstance(value,str) or len(value)>200:return False
    try:
        u=urlsplit(value);host=u.hostname or ""
        return (u.scheme in {"http","https"} and not u.username and not u.password and not u.port
                and not u.query and not u.fragment and u.path in {"/ubuntu","/ubuntu-ports"}
                and (host in {"archive.ubuntu.com","security.ubuntu.com","ports.ubuntu.com"} or
                     re.fullmatch(r"[a-z]{2}\.archive\.ubuntu\.com",host)) and
                value==f"{u.scheme}://{host}{u.path}")
    except ValueError:
        return False

def policy():
    secure_dir(ROOT)
    p=json_read(POLICY)
    fields={"machine_id","codename","arch","archive","security","components","keyring_sha256","recovery","kernel"}
    require(isinstance(p,dict) and set(p)==fields,"invalid one-time policy")
    require(isinstance(p["machine_id"],str) and re.fullmatch(r"[a-f0-9]{32}",p["machine_id"]) and
            p["machine_id"]==MACHINE.read_text().strip() and
            isinstance(p["codename"],str) and re.fullmatch(r"[a-z0-9-]{1,32}",p["codename"]) and
            base.release_os()==("ubuntu",p["codename"]) and
            isinstance(p["arch"],str) and ARCH.fullmatch(p["arch"]) and
            p["arch"]==run(("/usr/bin/dpkg","--print-architecture")).strip(),
            "policy host/release mismatch")
    require(repo_url(p["archive"]) and repo_url(p["security"]) and isinstance(p["components"],list) and
            1<=len(p["components"])<=4 and set(p["components"])<=COMPONENTS and
            len(set(p["components"]))==len(p["components"]),"only root-reviewed Ubuntu repositories")
    require(isinstance(p["keyring_sha256"],str) and HEX.fullmatch(p["keyring_sha256"]) and
            sha(KEYRING,16*1024*1024)==p["keyring_sha256"],"Ubuntu keyring pin changed")
    r=p["recovery"]
    require(isinstance(r,dict) and set(r)=={"independent_console_verified","matching_vm_rehearsed","restore_tested"} and
            all(r[k] is True for k in r),"verified independent recovery enrollment required")
    k=p["kernel"]
    require(isinstance(k,dict) and set(k)=={"enabled","boot_rollback_rehearsed"} and
            all(type(k[x]) is bool for x in k) and (not k["enabled"] or k["boot_rollback_rehearsed"]),
            "separate kernel boot/recovery enrollment required")
    return p

def policy_pin():
    first=sha(POLICY,1024*1024)
    p=policy()
    require(first==sha(POLICY,1024*1024),"policy changed during review")
    return p,first

def stage(job,kind,action,phase,**extra):
    record={"id":job,"kind":kind,"action":action,"phase":phase,"percent":100 if phase=="completed" else None,
            "updated_at":int(time.time()),**extra}
    json_write(STATE,record)
    print(f"XCache policy operation {job} {kind} {action} {phase}",flush=True)

@contextlib.contextmanager
def lock():
    secure_dir(ACTIVATION.parent)
    fd=os.open(ACTIVATION.parent/"maintenance.lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        st=os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and not st.st_mode&0o077,"untrusted worker lock")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);yield
    finally:
        os.close(fd)

def prepared_path(kind):
    require(kind in KIND,"unknown update scope")
    return ROOT/("prepared-"+kind+".json")

def consume_activation(action,expected_kind=None):
    secure_dir(ACTIVATION.parent)
    a=json_read(ACTIVATION)
    require(isinstance(a,dict) and set(a)=={"id","kind","action","pin","expires"} and
            isinstance(a["id"],str) and ID.fullmatch(a["id"]) and a["kind"] in KIND and
            a["action"]==action and (expected_kind is None or expected_kind==a["kind"]) and
            isinstance(a["pin"],str) and HEX.fullmatch(a["pin"]) and
            type(a["expires"]) is int and time.time()<a["expires"]<=time.time()+120,
            "missing or expired web activation")
    expected=POLICY if action=="prepare" else prepared_path(a["kind"])
    require(a["pin"]==sha(expected,4*1024*1024),"policy or prepared plan changed after confirmation")
    ACTIVATION.unlink()
    fd=os.open(ACTIVATION.parent,os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)
    return a

def prepare_workspace(work,p,network):
    work.mkdir(mode=0o700)
    for name in ("archives","archives/partial","lists","lists/partial","empty","debs","methods"):
        (work/name).mkdir(mode=0o700)
    write_atomic(work/"empty.conf",b"")
    source=work/"sources.list"
    if network:
        sources=[]
        for uri,pocket in ((p["archive"],p["codename"]),(p["archive"],p["codename"]+"-updates"),
                           (p["security"],p["codename"]+"-security")):
            freshness=" valid-until-max=172800" if pocket.endswith(("-updates","-security")) else ""
            sources.append(f"deb [arch={p['arch']} signed-by={KEYRING}{freshness}] {uri} {pocket} {' '.join(p['components'])}")
        write_atomic(source,("\n".join(sources)+"\n").encode())
    else:
        write_atomic(source,b"")
        for method in ("file","copy","store"):
            target=Path("/usr/lib/apt/methods")/method
            st=target.stat()
            require(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022 and st.st_mode&0o111,
                    "untrusted local APT transport")
            (work/"methods"/method).symlink_to(target)
    extra=(f'Dir::Bin::methods "{work}/methods/";\n' if not network else "")
    hook=(f'DPkg::Pre-Invoke {{ "/usr/bin/python3 -I {HELPER} --precheck"; }};\n' if not network else "")
    cfg=f'''
Dir::Etc::parts "{work}/empty";
Dir::Etc::main "{work}/empty.conf";
Dir::Etc::sourcelist "{source}";
Dir::Etc::sourceparts "{work}/empty";
Dir::State::lists "{work}/lists/";
Dir::Cache::archives "{work}/archives/";
Dir::Cache::pkgcache "";
Dir::Cache::srcpkgcache "";
{extra}
Acquire::AllowInsecureRepositories "false";
Acquire::AllowDowngradeToInsecureRepositories "false";
Acquire::Check-Valid-Until "true";
Acquire::Check-Date "true";
Acquire::AllowWeakRepositories "false";
Acquire::AllowReleaseInfoChange "false";
APT::Get::AllowUnauthenticated "false";
APT::Get::AutomaticRemove "false";
APT::Install-Recommends "false";
APT::Install-Suggests "false";
DPkg::Lock::Timeout "0";
DPkg::Options {{ "--force-confold"; }};
#clear DPkg::Pre-Invoke;
#clear DPkg::Post-Invoke;
#clear DPkg::Pre-Install-Pkgs;
{hook}
'''
    config=work/"apt.conf"
    write_atomic(config,cfg.encode())
    return config

def apt(args,config,timeout=120,cwd=None):
    return run(("/usr/bin/apt-get",*args),config=config,timeout=timeout,cwd=cwd)

def verify_indexes(cfg,p):
    # apt update verifies all Release signatures against the pinned signed-by
    # keyring. Independently reject unexpected Release identity/pocket targets.
    raw=apt(("indextargets",),cfg)
    suites={p["codename"],p["codename"]+"-updates",p["codename"]+"-security"}
    seen=set()
    for r in base.control_records(raw.encode()):
        if r.get("Identifier")!="Packages":continue
        suite=r.get("Suite")
        require(r.get("Trusted")=="yes" and r.get("Origin")=="Ubuntu" and r.get("Label")=="Ubuntu" and
                r.get("Codename")==p["codename"] and suite in suites and r.get("Component") in p["components"] and
                r.get("Architecture") in (p["arch"],"all"),"unexpected repository identity or suite")
        seen.add(suite)
    require(seen==suites,"missing verified Ubuntu release pocket")

def parse_plan(out,discovery=False,native_arch=None,annotation_edges=None):
    """APT 3 Inst tails describe temporary broken package states, not commands.
    Only a successful native plan whose exact matching configurations resolve
    every named reference can proceed to signed package review/offline replay.
    """
    if native_arch is None:native_arch=run(("/usr/bin/dpkg","--print-architecture")).strip()
    require(ARCH.fullmatch(native_arch) and native_arch!="all","invalid native architecture")
    installs,configs,config_order,annotations={},{},{},[]
    def qualifier_matches(qualifier,arch):
        return qualifier is None or qualifier==arch or (arch=="all" and qualifier==native_arch)
    for position,line in enumerate(out.splitlines()):
        require(not line.startswith(("Remv ","Purg ")),"plan contains removals")
        if line.startswith("Inst "):
            m=re.fullmatch(r"Inst ([a-z0-9][a-z0-9+.-]+)(?::([a-z0-9-]+))?(?: \[([^\]]+)\])? \(([^\s()]+)[^()\r\n]* \[([a-z0-9-]+)\]\)(?: \[((?:[a-z0-9][a-z0-9+.-]{0,127}:[a-z0-9-]{1,32} ){0,32})\])?",line)
            require(m is not None,"unrecognized installation plan")
            name,qualifier,old,new,arch,tail=m.groups()
            require(NAME.fullmatch(name) and VER.fullmatch(new) and ARCH.fullmatch(arch) and
                    (old is None or VER.fullmatch(old)) and qualifier_matches(qualifier,arch),
                    "invalid package plan")
            k=(name,arch)
            require(k not in installs,"duplicate package plan")
            if old:
                if discovery and old==new:
                    pass  # Discovery may report a same-version reinstall; never select it.
                else:
                    require(subprocess.run(("/usr/bin/dpkg","--compare-versions",new,"gt",old),env=ENV,
                                           check=False).returncode==0,"downgrade/reinstall not permitted")
            installs[k]={"name":name,"arch":arch,"from":old,"to":new}
            if tail:
                refs=tail.split()
                require(len(set(refs))==len(refs),"duplicate transient dependency annotation")
                annotations.extend((k,position,tuple(ref.split(":"))) for ref in refs)
        elif line.startswith("Conf "):
            m=re.fullmatch(r"Conf ([a-z0-9][a-z0-9+.-]+)(?::([a-z0-9-]+))? \(([^\s()]+)[^()\r\n]* \[([a-z0-9-]+)\]\)",line)
            require(m is not None,"unrecognized configuration plan")
            name,qualifier,new,arch=m.groups()
            k=(name,arch)
            require(qualifier_matches(qualifier,arch) and k in installs and k not in configs,
                    "unexpected configuration")
            configs[k]=new
            config_order[k]=position
    require(configs=={k:v["to"] for k,v in installs.items()},"unexpected package configuration")
    require(len(installs)<=MAX_PACKAGES,"too many changes in one maintenance window")
    for source,position,(name,ref_arch) in annotations:
        # APT reports :amd64 for Architecture: all on native amd64 hosts.
        # Never map foreign architecture aliases or choose an ambiguous match.
        require(NAME.fullmatch(name) and ARCH.fullmatch(ref_arch),"invalid transient dependency annotation")
        candidates=[(name,ref_arch)]
        if ref_arch==native_arch:candidates.append((name,"all"))
        actual=[k for k in candidates if k in installs]
        require(len(actual)==1 and config_order[actual[0]]>position,
                "unresolved or ambiguous transient dependency annotation")
        if annotation_edges is not None:annotation_edges.append((source,actual[0]))
    return list(installs.values())

def package_arg(x):
    return x["name"]+(":"+x["arch"] if x["arch"]!="all" else "")+"="+x["to"]

def plan_scope(kind,config,native_arch=None):
    broad_output=apt(("-s","--with-new-pkgs","upgrade"),config)
    edges=[]
    try:broad=parse_plan(broad_output,discovery=True,native_arch=native_arch,annotation_edges=edges)
    except Refuse:
        write_atomic(ROOT/"diagnostic.log",broad_output[-16384:].encode());raise
    held=re.search(r"([0-9]+) not upgraded\.",broad_output)
    held_count=int(held[1]) if held else 0
    if kind=="routine":
        # Explicit installed non-kernel roots; new dependencies are determined
        # by a second exact simulation, not accidentally pulled from kernel changes.
        targets=[x for x in broad if x["from"] is not None and x["from"]!=x["to"] and not KERNEL.match(x["name"]) and x["name"] not in TRUST_PACKAGES]
    else:
        targets=[x for x in broad if KERNEL.match(x["name"]) and x["from"]!=x["to"]]
    # Keep known transient dependency groups together. If a reviewed group
    # crosses the routine/kernel/trust boundary or includes a reinstall,
    # defer the entire connected group, not unrelated upgrades.
    itemkey=lambda x:(x["name"],x["arch"])
    rows={itemkey(x):x for x in broad}
    forbidden={k for k,x in rows.items() if bool(KERNEL.match(x["name"]))!=(kind=="kernel") or
               x["name"] in TRUST_PACKAGES or x["from"]==x["to"]}
    grouped=set()
    changed=True
    while changed:
        changed=False
        for a,b in edges:
            if a in forbidden or b in forbidden or a in grouped or b in grouped:
                prev=len(grouped);grouped.update((a,b));changed|=len(grouped)!=prev
    targets=[x for x in targets if itemkey(x) not in grouped]
    if not targets:return [],len(broad)+held_count

    def solve(selected):
        if not selected:return []
        plan=parse_plan(apt(("-s","--no-remove","--no-install-recommends","install",*(package_arg(x) for x in selected)),config),
                        native_arch=native_arch)
        wanted={(x["name"],x["arch"],x["to"]) for x in selected}
        got={(x["name"],x["arch"],x["to"]) for x in plan}
        require(wanted<=got,"APT changed explicitly reviewed targets")
        # A successful but cross-scope dependency solve does not authorize
        # any package writes. Isolate groups, then review only a safe exact set.
        if (any(itemkey(x) in grouped for x in plan) or
                not all(bool(KERNEL.match(x["name"]))==(kind=="kernel") and
                        x["name"] not in TRUST_PACKAGES for x in plan)):
            return None
        return plan

    plan=solve(targets)
    if plan is None:
        # Keep annotation-connected roots inseparable, including paths via
        # new (not explicitly selected) dependencies. Unrelated roots are
        # deterministically batched, with bounded native solver attempts.
        adjacency={}
        for a,b in edges:
            adjacency.setdefault(a,set()).add(b);adjacency.setdefault(b,set()).add(a)
        remaining={itemkey(x):x for x in targets}
        groups=[]
        while remaining:
            first=next(iter(remaining))
            seen={first};pending=[first]
            while pending:
                for neighbor in adjacency.get(pending.pop(),()):
                    if neighbor not in seen:seen.add(neighbor);pending.append(neighbor)
            members=[key for key in remaining if key in seen]
            groups.append([remaining.pop(key) for key in members])
        accepted=[];attempts=0
        def admit(batch):
            nonlocal accepted,attempts
            if not batch or attempts>=24:return
            candidate=accepted+[x for group in batch for x in group]
            attempts+=1
            if solve(candidate) is not None:
                accepted=candidate
            elif len(batch)>1:
                mid=len(batch)//2
                admit(batch[:mid]);admit(batch[mid:])
        if len(groups)>1:
            mid=len(groups)//2
            admit(groups[:mid]);admit(groups[mid:])
        # Fresh exact solve of only accepted roots. Unknown/malformed APT
        # output is never bypassed: parser/solver errors propagate.
        plan=solve(accepted)
        require(plan is not None,"accepted dependency groups changed scope")
    got={(x["name"],x["arch"],x["to"]) for x in plan}
    return plan,held_count+len([x for x in broad if (x["name"],x["arch"],x["to"]) not in got])

def signed_pin(x,config):
    data=run(("/usr/bin/apt-cache","show",package_arg(x)),config=config,timeout=30)
    candidates=[]
    for r in base.control_records(data.encode()):
        if (r.get("Package"),r.get("Version"),r.get("Architecture"))!=(x["name"],x["to"],x["arch"]):continue
        if not HEX.fullmatch(r.get("SHA256","")) or not r.get("Size","").isdigit():continue
        installed=r.get("Installed-Size","0")
        require(installed.isdigit(),"invalid installed size")
        candidates.append((r["SHA256"],int(r["Size"]),int(installed)*1024))
    require(candidates and len(set(candidates))==1,"ambiguous/missing signed package metadata")
    digest,size,installed=candidates[0]
    require(0<size<=2*1024**3 and installed<=8*1024**3,"package too large")
    return {**x,"sha256":digest,"size":size,"installed_size":installed}

def download_pins(plan,work,config):
    pins=[signed_pin(x,config) for x in plan]
    total=sum(x["size"] for x in pins)
    require(total<=MAX_BYTES and free_bytes(ROOT)>=total*3+512*1024**2,"insufficient disk space for reviewed download and offline staging")
    apt(("download",*(package_arg(x) for x in pins)),config,timeout=600,cwd=work/"debs")
    by_hash={}
    for file in (work/"debs").iterdir():
        require(file.suffix==".deb" and not file.is_symlink(),"unexpected downloaded entry")
        digest=sha(file,2*1024**3)
        require(digest not in by_hash,"duplicate downloaded package")
        by_hash[digest]=file
    require(set(by_hash)=={x["sha256"] for x in pins},"downloaded set differs from signed plan")
    for x in pins:
        file=by_hash[x["sha256"]]
        require(file.stat().st_size==x["size"],"downloaded package size mismatch")
        for field,value in (("Package",x["name"]),("Version",x["to"]),("Architecture",x["arch"])):
            require(run(("/usr/bin/dpkg-deb","--field",str(file),field)).strip()==value,"package metadata mismatch")
        file.rename(work/"debs"/(x["sha256"]+".deb"))
    return pins

def inventory():
    out=run(("/usr/bin/dpkg-query","-W","-f=${binary:Package}\\t${db:Status-Abbrev}\\t${Version}\\t${Architecture}\\n"))
    result={}
    for line in out.splitlines():
        cols=line.split("\t")
        require(len(cols)==4,"invalid dpkg inventory")
        key=(cols[0].split(":")[0],cols[3])
        require(key not in result,"ambiguous dpkg package identity")
        result[key]=(cols[1],cols[2])
    return result

def expected_inventory(before,plan):
    result=dict(before)
    for x in plan:
        k=x["name"],x["arch"]
        if x["from"] is None:require(k not in before,"expected new dependency is not new")
        else:require(before.get(k)==("ii ",x["from"]),"installed package changed")
        result[k]=("ii ",x["to"])
    return result

def free_bytes(path):
    fs=os.statvfs(path);return fs.f_bavail*fs.f_frsize

def running_release():
    value=run(("/usr/bin/uname","-r")).strip()
    require(RELEASE.fullmatch(value),"unsupported running kernel identity")
    return value

def boot_artifacts(release):
    require(RELEASE.fullmatch(release),"invalid kernel release")
    image=BOOT/("vmlinuz-"+release);initrd=BOOT/("initrd.img-"+release)
    # Real kernels may have symlink convenience names, but versioned artifacts
    # must be regular files and an actual versioned modules directory.
    require(image.is_file() and initrd.is_file() and image.stat().st_size>0 and
            initrd.stat().st_size>0 and (MODULES/release).is_dir(),"missing versioned boot artifacts")
    return {"image":sha(image,512*1024**2),"initrd":sha(initrd,1024**3)}

def kernel_preflight(p,plan):
    require(p["kernel"]["enabled"],"kernel updates require separate boot/recovery enrollment")
    running=running_release()
    installed=inventory()
    grub=BOOT/"grub/grub.cfg"
    require(grub.is_file(),"existing boot selection cannot be verified")
    grub_text=grub.read_text()
    candidates=sorted(BOOT.glob("vmlinuz-*"))
    require(1<=len(candidates)<=16,"unexpected number of existing kernel images")
    protected={}
    for image in candidates:
        release=image.name.removeprefix("vmlinuz-")
        require(RELEASE.fullmatch(release),"unknown boot artifact")
        pkgs=[k for k,v in installed.items() if k[0] in ("linux-image-"+release,"linux-image-unsigned-"+release) and v[0]=="ii "]
        require(len(pkgs)==1 and "vmlinuz-"+release in grub_text and "initrd.img-"+release in grub_text,
                "existing kernel package/boot entries cannot be verified")
        protected[release]=boot_artifacts(release)
    require(running in protected,"running bootable kernel package not verified")
    targets=[m[1] for x in plan if (m:=VERSIONED_IMAGE.fullmatch(x["name"])) and x["from"] is None]
    require(targets and not set(targets)&set(protected) and len(set(targets))==len(targets),"no new separate bootable kernel")
    require(not any(x["name"].endswith("-"+release) for x in plan for release in protected),
            "existing bootable kernel would be modified")
    root_need=sum(x.get("installed_size",0) for x in plan)+512*1024**2
    boot_need=sum(x.get("installed_size",0) for x in plan if VERSIONED_IMAGE.fullmatch(x["name"]))+256*1024**2
    require(free_bytes(Path("/"))>=root_need and free_bytes(BOOT)>=boot_need,"insufficient kernel staging/boot space")
    if Path("/sys/firmware/efi").exists():
        require(run(("/usr/bin/findmnt","-n","-M","/boot/efi")).strip() and free_bytes(BOOT/"efi")>=32*1024**2,
                "EFI mount/space unavailable")
    return {"running":running,"artifacts":protected,"targets":targets}

def plan_record(kind):
    raw=json_read(prepared_path(kind))
    require(isinstance(raw,dict) and set(raw)=={"id","kind","policy_sha","status_sha","expires","packages","deferred","boot"}
            and isinstance(raw["id"],str) and ID.fullmatch(raw["id"]) and raw["kind"]==kind and
            HEX.fullmatch(raw["policy_sha"]) and HEX.fullmatch(raw["status_sha"]) and
            type(raw["expires"]) is int and time.time()<raw["expires"] and isinstance(raw["packages"],list)
            and 1<=len(raw["packages"])<=MAX_PACKAGES,"prepared plan expired or invalid")
    return raw

def cleanup_workspaces(keep=()):
    # Only worker-owned directories with exact generated names. Content is
    # disposable download/index staging, never a cache or system data mount.
    retained=set(keep)
    for kind in KIND:
        try:
            record=json_read(prepared_path(kind))
            if ID.fullmatch(record.get("id","")):retained.add("prepare-"+record["id"])
        except Exception:pass
    for path in ROOT.iterdir():
        if re.fullmatch(r"(?:prepare|apply)-[a-f0-9]{32}",path.name) and path.name not in retained:
            secure_dir(path)
            device=ROOT.stat().st_dev
            require(path.stat().st_dev==device and not os.path.ismount(path),"unsafe staging mount")
            for current,dirs,_ in os.walk(path,followlinks=False):
                for name in dirs:
                    child=Path(current)/name
                    if not child.is_symlink():require(child.stat().st_dev==device and not os.path.ismount(child),"unsafe staging mount")
            shutil.rmtree(path)

def prepare(kind):
    require(not ACTIVE.exists(),"prior transaction needs independent recovery")
    p,pin=policy_pin()
    require(kind!="kernel" or p["kernel"]["enabled"],"kernel review unavailable")
    a=consume_activation("prepare",kind)
    require(a["pin"]==pin,"policy changed")
    job=a["id"];work=ROOT/("prepare-"+job)
    try:
        prepared_path(kind).unlink(missing_ok=True)
        cleanup_workspaces()
        stage(job,kind,"prepare","checking")
        before=inventory();status_sha=sha(STATUS,64*1024**2)
        require(not run(("/usr/bin/dpkg","--audit")).strip(),"package database requires repair")
        cfg=prepare_workspace(work,p,True)
        apt(("update","-o","APT::Update::Error-Mode=any"),cfg,timeout=300)
        verify_indexes(cfg,p)
        stage(job,kind,"prepare","reviewing")
        plan,deferred=plan_scope(kind,cfg,p["arch"])
        if not plan:
            prepared_path(kind).unlink(missing_ok=True)
            stage(job,kind,"prepare","completed",verified=True,package_count=0,deferred=deferred)
            return
        stage(job,kind,"prepare","downloading",package_count=len(plan))
        pins=download_pins(plan,work,cfg)
        boot=kernel_preflight(p,pins) if kind=="kernel" else None
        require(inventory()==before and sha(STATUS,64*1024**2)==status_sha and sha(POLICY,1024*1024)==pin,
                "host changed during preparation")
        record={"id":job,"kind":kind,"policy_sha":pin,"status_sha":status_sha,
                "expires":int(time.time())+1800,"packages":pins,"deferred":deferred,"boot":boot}
        json_write(prepared_path(kind),record)
        stage(job,kind,"prepare","completed",verified=True,package_count=len(pins),deferred=deferred)
    except Exception as exc:
        prepared_path(kind).unlink(missing_ok=True)
        stage(job,kind,"prepare","refused",error=str(exc) if isinstance(exc,Refuse) else type(exc).__name__)
        raise

def copy_packages(record,work):
    src=ROOT/("prepare-"+record["id"])/"debs"
    secure_dir(src.parent);secure_dir(src)
    files=[]
    for x in record["packages"]:
        require(isinstance(x,dict) and set(x)=={"name","arch","from","to","sha256","size","installed_size"} and
                NAME.fullmatch(x["name"]) and ARCH.fullmatch(x["arch"]) and VER.fullmatch(x["to"]) and
                HEX.fullmatch(x["sha256"]) and type(x["size"]) is int and 0<x["size"]<=2*1024**3,
                "invalid pinned package")
        original=src/(x["sha256"]+".deb");copy=work/"debs"/original.name
        require(sha(original,x["size"])==x["sha256"] and original.stat().st_size==x["size"],"prepared package changed")
        with base.checked(original,x["size"]) as inp, copy.open("xb") as out:
            shutil.copyfileobj(inp,out);out.flush();os.fsync(out.fileno())
        require(sha(copy,x["size"])==x["sha256"],"copied package changed")
        files.append(str(copy))
    return files

def precheck():
    data=json_read(ACTIVE)
    require(set(data)=={"id","status_sha","policy_sha","files"} and ID.fullmatch(data["id"]) and
            sha(STATUS,64*1024**2)==data["status_sha"] and sha(POLICY,1024*1024)==data["policy_sha"],
            "database or policy changed under APT transaction locks")
    work=ROOT/("apply-"+data["id"])/"debs"
    secure_dir(work.parent);secure_dir(work)
    for digest,size in data["files"]:
        require(HEX.fullmatch(digest) and sha(work/(digest+".deb"),size)==digest,"local package changed")

def apply():
    require(not ACTIVE.exists(),"prior transaction needs independent recovery")
    p,pin=policy_pin();a=consume_activation("apply");kind=a["kind"];job=a["id"];attempted=False
    try:
        stage(job,kind,"apply","verifying")
        record=plan_record(kind)
        require(a["pin"]==sha(prepared_path(kind),4*1024**2) and record["policy_sha"]==pin and
                record["status_sha"]==sha(STATUS,64*1024**2),"prepared plan changed")
        require(not run(("/usr/bin/dpkg","--audit")).strip(),"package database requires repair")
        before=inventory();expected=expected_inventory(before,record["packages"])
        require(all(bool(KERNEL.match(x["name"]))==(kind=="kernel") for x in record["packages"]),"wrong plan scope")
        if kind=="kernel":require(kernel_preflight(p,record["packages"])==record["boot"],"boot recovery baseline changed")
        work=ROOT/("apply-"+job);cfg=prepare_workspace(work,p,False);paths=copy_packages(record,work)
        stage(job,kind,"apply","simulating")
        actual=parse_plan(apt(("-s","--no-remove","--no-install-recommends","install",*paths),cfg),native_arch=p["arch"])
        approved=[{k:x[k] for k in ("name","arch","from","to")} for x in record["packages"]]
        key=lambda x:(x["name"],x["arch"])
        require(sorted(actual,key=key)==sorted(approved,key=key),"offline simulation differs from signed plan")
        require(time.time()<record["expires"] and sha(STATUS,64*1024**2)==record["status_sha"] and
                sha(POLICY,1024*1024)==pin,"prepared plan expired/changed")
        os.rename(prepared_path(kind),ROOT/("consumed-"+job+".json"))
        fd=os.open(ROOT,os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
        json_write(ACTIVE,{"id":job,"status_sha":record["status_sha"],"policy_sha":pin,
                           "files":[[x["sha256"],x["size"]] for x in record["packages"]]})
        stage(job,kind,"apply","applying",package_count=len(paths));attempted=True
        apt(("-y","--no-remove","--no-install-recommends","install",*paths),cfg,timeout=1200)
        stage(job,kind,"apply","verifying-result",package_count=len(paths))
        require(inventory()==expected and not run(("/usr/bin/dpkg","--audit")).strip(),"installed inventory differs")
        if kind=="kernel":
            grub=(BOOT/"grub/grub.cfg").read_text()
            for old,artifacts in record["boot"]["artifacts"].items():
                require(boot_artifacts(old)==artifacts and "vmlinuz-"+old in grub and "initrd.img-"+old in grub,
                        "existing kernel recovery artifact or boot entry changed")
            for target in record["boot"]["targets"]:
                boot_artifacts(target)
                require("vmlinuz-"+target in grub and "initrd.img-"+target in grub,"new kernel boot entry missing")
        ACTIVE.unlink()
        stage(job,kind,"apply","completed",verified=True,package_count=len(paths),reboot_required=kind=="kernel")
        # Never turn an already verified operation into a failure because
        # optional scratch-space cleanup failed afterwards.
        try:cleanup_workspaces()
        except Exception:pass
    except Exception as exc:
        stage(job,kind,"apply","recovery-required" if attempted else "refused",
              error=str(exc) if isinstance(exc,Refuse) else type(exc).__name__,recovery_required=attempted)
        raise

def status():
    secure_dir(ROOT)
    record=json_read(STATE) if STATE.exists() else None
    try:
        p,pin=policy_pin()
    except Exception:
        return {"supported":False,"kernel_supported":False,"policy_sha":None,"plans":{},"job":record,"recovery_required":ACTIVE.exists()}
    plans={}
    for kind in sorted(KIND):
        try:
            r=plan_record(kind)
            require(r["policy_sha"]==pin and r["status_sha"]==sha(STATUS,64*1024**2),"stale plan")
            plans[kind]={"pin":sha(prepared_path(kind),4*1024**2),"count":len(r["packages"]),"deferred":r["deferred"],
                        "expires":r["expires"],"items":[{k:x[k] for k in ("name","arch","from","to")} for x in r["packages"]]}
        except Exception:
            pass
    return {"supported":True,"kernel_supported":p["kernel"]["enabled"],"policy_sha":pin,"plans":plans,
            "job":record,"recovery_required":ACTIVE.exists()}

def main():
    require(os.geteuid()==0,"root only")
    secure_dir(ROOT)
    args=sys.argv[1:]
    if args==["--status"]:print(json.dumps(status()))
    elif args==["--precheck"]:precheck()
    elif args in (["--prepare-routine"],["--prepare-kernel"]):
        with lock():prepare(args[0].removeprefix("--prepare-"))
    elif args==["--apply"]:
        with lock():apply()
    else:raise Refuse("unsupported fixed operation")

if __name__=="__main__":
    try:main()
    except Exception as exc:
        print(str(exc) if isinstance(exc,Refuse) else type(exc).__name__,file=sys.stderr)
        sys.exit(1)
