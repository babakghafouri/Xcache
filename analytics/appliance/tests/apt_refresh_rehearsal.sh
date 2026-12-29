#!/bin/bash
# Isolated GitHub-hosted VM only. Exercises the exact signed index worker.
set -euo pipefail
[[ $(id -u) = 0 && ${GITHUB_ACTIONS:-} = true ]]
cd "$(dirname "$0")/.."
for p in /etc/systemd/system/xcache-ops.service /etc/systemd/system/xcache-apt-refresh.service /etc/xcache/apt-refresh.conf /etc/apt/apt.conf.d/99-xcache-ci-fixture; do
    [[ ! -e "$p" && ! -L "$p" ]] || { echo "Refusing pre-existing fixture path: $p" >&2; exit 1; }
done
root=$(mktemp -d /var/lib/xcache-apt-rehearsal.XXXXXXXX)
chmod 755 "$root"
lists=/var/lib/apt/lists/xcache-fixture-$$
cache=/var/cache/apt/xcache-fixture-$$
mkdir -p "$lists" "$cache"
chmod 755 "$lists" "$cache"
server=
cleanup(){
    systemctl stop xcache-apt-refresh.service xcache-ops.service || true
    systemctl reset-failed xcache-apt-refresh.service || true
    rm -f /etc/systemd/system/xcache-ops.service /etc/systemd/system/xcache-apt-refresh.service /etc/xcache/apt-refresh.conf /etc/apt/apt.conf.d/99-xcache-ci-fixture
    systemctl daemon-reload || true
    [[ -z "$server" ]] || kill "$server" 2>/dev/null || true
    rm -rf "$root" "$lists" "$cache"
}
trap cleanup EXIT
arch=$(dpkg --print-architecture)
repo="$root/repo"
mkdir -p "$repo/dists/stable/main/binary-$arch" "$repo/pool/main/x" "$root/package/DEBIAN" "$root/gnupg"
chmod 700 "$root/gnupg"
cat > "$root/package/DEBIAN/control" <<'EOF'
Package: xcache-ci-signed-index-fixture
Version: 1.0
Architecture: all
Maintainer: XCache CI <fixture@example.invalid>
Description: Synthetic package for signed index-only refresh rehearsal
EOF
dpkg-deb --build "$root/package" "$repo/pool/main/x/fixture.deb" >/dev/null
pkg="$repo/pool/main/x/fixture.deb"
index="$repo/dists/stable/main/binary-$arch/Packages"
{
    cat "$root/package/DEBIAN/control"
    printf 'Filename: pool/main/x/fixture.deb\nSize: %s\nSHA256: %s\n\n' "$(stat -c %s "$pkg")" "$(sha256sum "$pkg" | cut -d' ' -f1)"
} > "$index"
gzip -n -c "$index" > "$index.gz"
release="$repo/dists/stable/Release"
{
    printf 'Origin: XCache CI fixture\nLabel: XCache CI fixture\nSuite: stable\nCodename: stable\nDate: %s\nArchitectures: %s\nComponents: main\nSHA256:\n' "$(LC_ALL=C date -Ru)" "$arch"
    for file in "$index" "$index.gz"; do
        printf ' %s %s %s\n' "$(sha256sum "$file" | cut -d' ' -f1)" "$(stat -c %s "$file")" "${file#"$repo/dists/stable/"}"
    done
} > "$release"
gpg --homedir "$root/gnupg" --batch --pinentry-mode loopback --passphrase '' --quick-generate-key 'XCache signed fixture <fixture@example.invalid>' ed25519 sign 0
gpg --homedir "$root/gnupg" --batch --export > "$root/fixture.gpg"
chmod 644 "$root/fixture.gpg"
gpg --homedir "$root/gnupg" --batch --pinentry-mode loopback --passphrase '' --clearsign --output "$repo/dists/stable/InRelease" "$release"
python3 -u - "$repo" "$root/port" >"$root/http.log" 2>&1 <<'PY' &
import functools,sys
from pathlib import Path
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
handler=functools.partial(SimpleHTTPRequestHandler,directory=sys.argv[1])
server=ThreadingHTTPServer(("127.0.0.1",0),handler)
Path(sys.argv[2]).write_text(str(server.server_port))
server.serve_forever()
PY
server=$!
for i in $(seq 1 50); do [[ -s "$root/port" ]] && break; sleep .1; done
port=$(cat "$root/port")
printf 'deb [signed-by=%s] http://127.0.0.1:%s stable main\n' "$root/fixture.gpg" "$port" > "$root/sources.list"
cat > /etc/apt/apt.conf.d/99-xcache-ci-fixture <<EOF
Dir::Etc::sourcelist "$root/sources.list";
Dir::Etc::sourceparts "-";
Dir::State::lists "$lists";
Dir::Cache "$cache";
Acquire::Languages "none";
APT::Update::Post-Invoke-Success { "touch $lists/forbidden-hook"; };
EOF
cat > /etc/systemd/system/xcache-ops.service <<'EOF'
[Unit]
Description=Isolated XCache CI dependency fixture
[Service]
Type=oneshot
ExecStart=/usr/bin/true
RemainAfterExit=yes
EOF
# Migrate exact old bytes, as deployed on the affected host.
sed '/^Type=oneshot$/aUser=root\nGroup=root' xcache-apt-refresh.service >/etc/systemd/system/xcache-apt-refresh.service
chmod 644 /etc/systemd/system/xcache-apt-refresh.service
systemctl daemon-reload
systemctl start xcache-ops.service
bash install-update-worker.sh --reviewed-apt-sources
cmp -s xcache-apt-refresh.service /etc/systemd/system/xcache-apt-refresh.service
cmp -s apt-refresh.conf /etc/xcache/apt-refresh.conf
# Same effective protections, UID drop from the implicit default root.
properties=()
while IFS= read -r line; do
    case "$line" in UMask=*|ProtectSystem=*|ReadWritePaths=*|ProtectHome=*|PrivateTmp=*|NoNewPrivileges=*|ProtectKernelTunables=*|ProtectKernelModules=*|ProtectControlGroups=*|RestrictAddressFamilies=*|InaccessiblePaths=*|CapabilityBoundingSet=*)
        properties+=("--property=$line");;
    esac
done < xcache-apt-refresh.service
systemd-run --wait --pipe --collect --service-type=exec "${properties[@]}" /usr/bin/python3 -c '
import os,pwd
assert os.geteuid()==0
assert any(line.split()==["NoNewPrivs:","1"] for line in open("/proc/self/status"))
u=pwd.getpwnam("_apt")
os.setegid(u.pw_gid);os.seteuid(u.pw_uid)
assert os.geteuid()==u.pw_uid
os.seteuid(0);os.setegid(0)
assert os.geteuid()==0
print("APT _apt sandbox UID drop verified; NoNewPrivileges remains set")
'
dpkg-query -W > "$root/before"
systemctl start xcache-apt-refresh.service
dpkg-query -W > "$root/after"
cmp "$root/before" "$root/after"
test ! -e "$lists/forbidden-hook"
test "$(systemctl show xcache-apt-refresh.service -p ActiveState --value)" = inactive
test "$(systemctl show xcache-apt-refresh.service -p Result --value)" = success
grep -q 'GET /dists/stable/InRelease' "$root/http.log"
grep -q 'GET /dists/stable/main/binary-' "$root/http.log"
journalctl -u xcache-apt-refresh.service --no-pager -n 40
! journalctl -u xcache-apt-refresh.service --no-pager | grep -Ei 'unsandboxed|seteuid.*failed|setresuid.*failed'
printf 'Verified exact signed APT worker on %s; installed packages unchanged.\n' "$(lsb_release -ds 2>/dev/null || cat /etc/os-release | head -1)"
