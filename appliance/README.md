# XCache adaptive appliance — release candidate

This is the unified clean-install candidate for the pilot XCache cache/analytics stack on Ubuntu Server 26.04. It combines the validated adaptive host profiles with the Analytics dashboard, graphical ASN Usage, Add Card catalog, optional XCache Maintenance host controls with configuration download/restore, an opt-in SSH terminal console with guarded storage management, and experimental read-only Live Map / Insights. The standard distribution kernel is retained. The cache uses the standard dedicated Compose default bridge and publishes TCP 80/443 only; the bundled pre-start/post-start self-loop guard is mandatory. The cache uses the official upstream [LANCache monolithic](https://github.com/lancachenet/monolithic) image pinned to the tested digest; upstream source, license and trademark notices remain in this repository.

No credentials, host SSH keys, network or machine identities, storage UUIDs, customer data, database exports or DNS/router rules are bundled. This branch is a release candidate, not an instruction to cut over production.

## Which stack should I install?

- `appliance/`: the Ubuntu bootstrap, adaptive kernel/cache/Analytics sizing profiles, pinned cache container and systemd services.
- `analytics/`: the actual pilot ClickHouse, collector, FastAPI and MikroDash frontend; it reads existing cache logs and capacity. `analytics/appliance/` is the separately enabled, narrow host-operation agent and its UI/API integration.
- The root `docker-compose.yml`, `Dockerfile`, `Api/`, `Web/`, `rust-processor/`, `Tests/` and upstream documentation serve the independent inherited manager product. They are intentionally retained. **Do not run the root Compose stack as the XCache adaptive appliance.**

## New isolated VM: clean installation

1. Install Ubuntu Server 26.04 minimal amd64 with SSH and security updates. Use a separate system disk and verify the host identity/SSH access securely.
2. Identify and explicitly authorize the separate empty cache device. Format it as XFS only when approved and persistently mount it by UUID at `/mnt/lancache` with `noatime`. **This installer never formats a disk.** Check the mount is the intended separate device, not the OS filesystem.
3. Clone the release candidate on that new host, inspect the approved commit and review the installer. To install the cache and Analytics together:

   ```bash
   sudo git clone --single-branch --branch feature/xcache-stock-bridge-guarded https://github.com/babakghafouri/Xcache.git /opt/xcache-analytics
   cd /opt/xcache-analytics
   git rev-parse HEAD
   # Compare with the approved CI-tested candidate SHA before proceeding.
   sudo bash appliance/check.sh
   sudo bash appliance/install.sh --analytics
   ```

   Use `sudo bash appliance/install.sh` without `--analytics` for the cache alone. A full installer run is for a **new** host: it refuses an existing installation. Do not rerun it on a live pilot. The constituent profiles and stack were validated on the existing isolated VM; a clean-VM installation using the consolidated script is still a release gate.

4. Verify the base services and isolated cache behavior before any management enablement:

   ```bash
   sudo systemctl is-active xcache-autotune.service xcache-lancache.service xcache-analytics.service
   sudo findmnt /mnt/lancache
   sudo sysctl net.ipv4.tcp_congestion_control
   sudo docker exec lancache nginx -t
   sudo docker ps
   ```

   Confirm a real HTTP test returns MISS followed by HIT, and the expected logs arrive in Analytics. Keep Unbound separate. Do not change subscriber DNS or route production traffic until an isolated pilot confirms origin resolution, cache correctness, security and measured capacity. Test any alternative upstream DNS policy independently.

5. Access Analytics through a trusted management tunnel or TLS reverse proxy. The installer generates independent random dashboard and database secrets in the root-owned local `analytics/.env`; keep it mode 0600 and read the credentials only on the private console. Never commit or publish it. The dashboard binds to server loopback port 8088 by default. For example, on a management workstation:

   ```bash
   ssh -N -L 18088:127.0.0.1:8088 <ssh-user>@<new-appliance>
   ```

   Before opening the normal dashboard, complete the local initial setup below. Then open `http://127.0.0.1:18088` in the workstation browser. A private administrator HTTPS endpoint is an alternative; do not expose this single-admin dashboard to subscribers or the public Internet. See [analytics/README.md](../analytics/README.md) for dashboard setup, metrics and the optional local GeoLite2 / DB-IP Lite files. DB-IP Lite attribution is retained in the dashboard. Missing databases or private/unmapped source addresses truthfully display Unknown, not invented ASN values; installing a database does not fabricate traffic or retroactively rewrite historical rows.

## Optional XCache Maintenance enablement

The normal base dashboard stays read-only. Enable the fixed-operation host agent separately after cache and Analytics health are established. On the exact fresh adaptive installation above:

```bash
cd /opt/xcache-analytics
# Use the actual browser origin, not the internal server port.
sudo bash analytics/appliance/prepare-operations.sh http://127.0.0.1:18088
# Preparation builds the images, installs the local agent, and stages the systemd drop-in.
# It deliberately does not restart the currently running Analytics services.
# Only after written preparation success and an approved maintenance window:
sudo systemctl restart xcache-analytics.service
sudo systemctl is-active xcache-ops.service xcache-analytics.service
```

For direct private HTTPS access, keep the existing secure primary origin and add the exact administrator HTTPS origin with the root-only configuration procedure in the linked maintenance guide. Optional explicitly listed private-IP HTTP is read-only; prefer HTTPS and do not expose plain HTTP publicly. Open **XCache Maintenance** in the dashboard navigation. Real status cards, named restart controls, configuration backup/download, limited same-host restore and persisted recent operation results are available only when the agent/relay are correctly configured. There is no arbitrary command endpoint, Docker socket in the web container, automatic disk format, factory reset, arbitrary archive extraction or DNS cutover. Reboot requires typing REBOOT and a separate confirmation; test an actual host reboot only in an explicitly scheduled isolated maintenance window. The configuration backup contains no cache objects, raw logs, database data or password files. The limited restore accepts the fingerprint of a selected downloaded ZIP only if its exact trusted local backup is retained; follow the linked procedure for the compatible mount and signed archive checks. It is not portable server-loss recovery.

See [analytics/appliance/README.md](../analytics/appliance/README.md) for the trust boundary, exact Compose override, configuration backup and rollback. The preparation script verifies the original adaptive systemd unit and local `.env`; if preparation fails it restores the prior local configuration without intentionally restarting Analytics.

## Optional XCache terminal console

After the base installation is healthy (and optionally after configuring Maintenance), enable the independent console on explicitly selected administrator accounts:

```bash
cd /opt/xcache-analytics
sudo bash appliance/console/install.sh --install
```

This defaults to root only. To also select an existing local operator account, append its username to `--install`. On the next interactive Bash SSH session with a TTY, the console opens automatically. Choose Q/Esc to return to the ordinary shell; use `XCACHE_NO_TUI=1` to skip automatic startup or launch `/usr/local/sbin/xcache-console` manually. No SSH or sudo configuration is changed. Privileged restart and reboot commands require root (or the operator's existing sudo authorization) and typed confirmation. Noninteractive SSH, SCP/SFTP and remote commands are unaffected. See [console/README.md](console/README.md) for all capabilities, scope and rollback:

```bash
sudo bash appliance/console/install.sh --uninstall
```

The graphical console uses a neutral, calm semantic palette and **5 Storage** opens numbered choices: view status, expand the existing cache disk, check an additional disk, and removal/shrink guidance. System storage is protected. The helper only proposes growth when actual standalone XFS geometry confirms new usable space; it requires exact UUID confirmation and a cache-service interruption. Independent additional disks can only be inspected with a read-only suitability preflight: they cannot be assigned, formatted, mounted, pooled or added to cache. See the [Storage Manager documentation](console/README.md#storage-manager-key-5) before any growth. No new disk adoption or destructive LVM executor is installed.

The authenticated SSH console also offers **6 Dashboard password**. It verifies the current dashboard password, hides entry, changes only the private dashboard credential and recreates only the frontend with a verified rollback path. It does not change Linux/SSH passwords. **7 Return to Linux shell** returns to the already authenticated SSH shell.

No reboot is required to install or uninstall this login feature.

### Optional physical VMware/tty1 kiosk

After the reviewed console installer, stage the separate read-only physical console:

```bash
sudo bash appliance/kiosk/install.sh --install
```

This makes the next physical tty1 boot enter `/usr/local/sbin/xcache-console --kiosk` as a locked nonroot account. It does not restart getty or reboot. Key 7 exits the read-only screen to ordinary `/bin/login` via agetty/PAM, then logout returns to the kiosk. No root autologin, logs, credential views, mutation, Docker access or privilege escalation are available without Linux authentication. Separate tty/SSH recovery is preserved. The next actual VM boot, PAM authentication and logout/fallback are isolated deployment gates, not proven by code CI. See [kiosk/README.md](kiosk/README.md) for rollback.

## Experimental Live Map / Insights

The Analytics page shows observed cache response flows, ranked services and hostnames, recorded HIT response bytes and average delivery rate, and host resource/latency screening from actual telemetry. The Insights view automatically identifies the primary default-route network interface and the logical block device of the enrolled cache filesystem; ambiguous, missing or tunnel paths remain Unknown. Overview retains manual device selection. It does not infer ISP-wide savings, physical topology, forecasts or negotiated link capability. Unknown/stale counters remain explicit; it is read-only. See [Analytics documentation](../analytics/README.md#live-map--insights-experimental-read-only-dashboard).

## Adaptive behavior

- `xcache-autotune.service` calculates kernel/network settings from actual CPU and RAM at boot. It enables in-tree BBR, applies fq to the standard VMware multiqueue interface while preserving multiqueue, sets bounded socket/backlog and dirty-write limits, logs applied values and saves original settings. Run `/usr/local/sbin/xcache-autotune --plan` for a no-write plan; stop/disable service and use `--rollback` to restore first-run settings.
- `xcache-lancache.service` verifies the enrolled XFS UUID, grows the **existing approved volume** with xfs_growfs, and regenerates cache size, free-space reserve, index, Nginx worker connections and thread count before recreating the container. A missing or mismatched mount prevents startup so objects cannot silently fill the OS disk. Enlarging the enrolled virtual disk is supported; new devices require explicit enrollment/design; XFS cannot shrink. The sizing formulas are starting points, not throughput guarantees.
- `xcache-analytics.service` derives container memory limits from actual host RAM. Analytics reads cache logs and a capacity probe; its database and state remain separate from the object cache. XCache Maintenance adds an optional local agent and leaves the adaptive resource-profile paths intact.

## Evidence and remaining release gates

- Isolated VMware pilot: Ubuntu kernel 7.0.0-56, 12 vCPU, approximately 15 GiB usable RAM, 300 GiB system SSD and 2 TiB XFS cache disk.
- BBR active; eight fq leaves; XFS mounted using UUID; official image Nginx 1.28.3; `nginx -t` passed. A real HTTP test returned MISS then HIT; after a controlled base-appliance reboot the services became healthy and the test object remained cached.
- Analytics, Add Card, ASN Usage, DB-IP fallback and XCache Maintenance source were tested separately; the graphical dashboard was deployed to the isolated pilot via a frontend-only update, preserving other service/container IDs. Unit and browser CI are not by themselves a production approval.
- On the isolated pilot, the reviewed terminal console automatically opened on a real interactive SSH login, returned to the shell with Q, and left noninteractive SSH commands unchanged. The reviewed Maintenance restore implementation was installed and the real configuration backup/download/limited same-host restore flow was verified. The branch brings these tested source histories together; it is not itself a new clean-VM rehearsal or a new deployed version.
- The guided product candidate starts from the reviewed authenticated release and integrates the separately tested semantic console/kiosk palette, automatic appliance-scope Insights selection, and numbered Storage Manager. A separate disposable-loop CI rehearsal exercises actual XFS expansion, data/metadata copy to LVM/XFS, switch/rollback and LVM extension with fixture disks exclusively; this does not install a live migration executor or authorize formatting additional disks. The merged revision is a code-only candidate; these additional changes have not been deployed or verified on a real pilot by this integration.
- The consolidated fresh installer still requires an end-to-end clean-VM rehearsal, validation on varied CPU/RAM and enrolled disk sizes, representative throughput/latency/load tests, reliable data backup/restore drills, administrator access review and separately approved production cutover. No host reboot is required just to use the graphical UI.

## Deferred roadmap (not implemented or approved for rollout)

- **Additional disks and storage pools:** the Storage screen supports guarded growth of the enrolled approved XFS volume and read-only additional-device preflight only. Design separate explicit, identity-checked enrollment for additional disks and multi-device allocation with failure handling, capacity limits and measured I/O. Never automatically format unknown disks; never shrink XFS. RAID/datastore capacity and cache throughput must be measured independently.
- **Apple content caching:** independent pilot with a supported Mac and Apple's native Content Caching service. Verify actual registration/discovery, network addressing, DNS requirements and publisher-supported transfer/storage behavior before designing the XCache integration. No proprietary XCC mechanism, automatic cache redirection, TLS interception or forced HTTPS downgrade is included here.
- **Portable ISO/OVA:** build only after fresh-install and recovery validation. Strip first-run tuning state, logs, machine IDs, cloud-init data, host/user SSH keys, storage UUIDs, local credentials, licensed database files and customer data; create fresh identities/secrets and enroll storage on first boot. Do not export the working VM with its private data.

See [RELEASE-AUDIT.md](RELEASE-AUDIT.md) for the consolidation scope and what was deliberately preserved.

## Optional private management HTTPS

For administrator access without an SSH tunnel, see
[Private management HTTPS](management-proxy/README.md). This optional
installer requires an explicit local private IPv4:8443 bind and a validated
IP-SAN certificate, leaves the existing dashboard on loopback, and does not
change any cache, DNS, or external reverse-proxy settings.


## Standard cache bridge and mandatory self-loop guard

The cache project is explicitly named `lancache` to retain the existing
`lancache_cachedomains` and `lancache_wwwdata` named volumes and the stock
exclusive `lancache_default` Compose bridge. Only TCP 80 and 443 are
published. There is no DNS container/port 53 and no change to the independent
Analytics networks, proxy/8443, cache mount, adaptive RAM/CPU sizing or pinned
image. The adaptive profile uses Docker's embedded resolver 127.0.0.11, not a forced direct Nginx resolver. Docker uses its existing configured upstreams; verify that those upstreams resolve real publisher origins rather than redirecting traffic back to this cache. Any alternative Docker DNS configuration requires separate validation. Docker bridge normally preserves externally routed client IPs;
localhost/hairpin traffic may have different source IPs, and NAT/conntrack
can add throughput overhead. Measure realistic concurrent load before cutover.

Fresh installation creates the enrolled filesystem profile and the stopped
Compose container/default network first, installs the dedicated self-loop
guard with its own nftables table/service, then starts the cache. It never
starts an unguarded bridge; the service requires the guard and managed
pre/post drop-in. If the bridge is missing, shared, ambiguous or protection
cannot be verified, startup must fail closed. The installer installs the
nft tool only if absent, masking an otherwise unconfigured generic
`nftables.service` before package installation; it never enables or flushes
the general firewall. Existing administrator firewall configuration is not
replaced. See [guard README](sni-guard/README.md) for exact optional public NAT
aliases (none guessed) and the dedicated rules.

### Existing isolated pilot: reviewed maintenance migration, not automatic

Do not rerun the fresh installer or remove any cache volume. A reviewed
operator must check exact working Compose project/volume names, enrolled XFS
mount identity, backup configuration, restore path, local recovery and
separate management endpoint before any outage. The old reviewed host
template SHA256 is
`359f0463793d6e2c78007ffaed5458c0dc023d56629c3387c74e7d6401e8f857`;
the new reviewed bridge template hash is
`739992897975b23c61c981b70a193269c2b584e9df2f116f93d6375e0e96ce78`.
Do not apply these steps to a customized/unreviewed host.

1. In a separately approved maintenance window, preserve root-only copies of
   existing Compose, unit, storage and guard configuration; record service
   state and current cache/Analytics/management health. Verify `nft` is
   installed using the above package policy. Do not start generic firewall
   services or modify DNS/router rules.
2. Stop the cache systemd unit; note any dependent Analytics unit that stops.
   Preserve all bind mounts and named volumes. Install the exact reviewed
   bridge `compose.yaml`, adaptive cache profile and cache unit. **Do not run down -v.**
3. From `/opt/lancache`, run the existing adaptive profile and
   `docker compose create --force-recreate` (create only, no start). Verify
   the stopped container, project, exclusive default bridge and correct
   retained volume names. Run the reviewed guard installer from the exact
   source checkout: `sudo bash appliance/sni-guard/install.sh --install`.
   Confirm guard service active and the expected pre/post dependency.
4. Reload systemd and start the guarded cache. Verify protection using
   `sudo /usr/local/sbin/xcache-sni-guard status` (exact host scope plus
   namespace-local verification), Nginx syntax, TCP 80/443, controlled
   MISS/HIT, legitimate SNI TLS, blocked own-address canary, cache data and
   actual client-IP/log accounting. Restore only previously active dependent
   Analytics services as needed and verify 8443 unchanged.
5. On any failure, keep the cache stopped and use the local recovery console.
   Do not launch an unguarded bridge or blindly restore the old host
   template. Review the saved config/guard scope before any manual recovery.

A retained, authentic old host-network backup can be previewed, but the
web restore will not issue any restore token for it. The exact bridge
template is restorable only with the reviewed active guard dependency; the
agent repeats checks before writing. Guard networking, aliases, service
definitions, and runtime cache data are not reconstructed by this limited
configuration restore.


## Local initial dashboard setup (fresh appliance installs only)

A fresh `install.sh --analytics` provisions the known initial `admin / xcache`
credential **only in a locked, loopback-bound dashboard**. It cannot grant a
normal browser session, Basic CLI authentication, data API, WebSocket, or host
operation. Existing installs and manual analytics setups retain their current
credentials; only the clean installer sets the root-owned initial marker.
Do not enable a management proxy, expose dashboard ports or use default
credentials on the Internet.

From the authenticated local root administrator console, run:

```bash
sudo /usr/local/sbin/xcache-initial-setup
```

Open the indicated **http://127.0.0.1:18089/** address on the same host, or use
an SSH local forward to the same loopback port (e.g. `ssh -L 18089:127.0.0.1:18089 root@<private-host>`
from the authorized workstation). This temporary graphical setup page uses the
same XCache login design. Open the one-time URL printed in the root terminal (the proof stays in the
URL fragment and is immediately removed from browser history by the page),
then enter `admin` and `xcache` only. If the fragment is lost, the page also
accepts the same console code in a fallback field. Even a forwarded or spoofed browser
Host cannot turn the public default password into a setup session. The
setup-only cookie authorizes only the mandatory new-password form. Choose
16–72 ASCII characters from letters, digits and `._~!@%+=,:/-` and repeat it.
No ordinary dashboard access is allowed during setup. The temporary root
listener is bound only to IPv4 loopback, expires in ten minutes, closes after
one attempt to rotate, never shares the normal dashboard session, and is
never installed as an unattended service. No persistent bootstrap socket or
web-container Docker privilege is added.

Rotation uses the existing root-only audited password helper: a durable
private rollback marker, locked candidate verification first, then unlock
and reverify through frontend-only recreation. ClickHouse, collector, backend,
cache and Linux/SSH credentials are unaffected. A failed operation restores
the prior locked configuration where possible, or keeps a root-only recovery
marker and requires local review. Do not retry until local state is clear.
After success, open the normal dashboard and sign in with the new password.
Only then may a reviewed private HTTPS management proxy be installed.

If the setup browser cannot be reached securely, the local root-console fallback is:

```bash
sudo /usr/local/sbin/xcache-dashboard-password --initial-setup
```

Both flows require the original root-owned first-install marker and exact
loopback dashboard bind. Neither supports public Internet initial setup.
