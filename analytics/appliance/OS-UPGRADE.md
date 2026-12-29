# Reviewed offline package upgrade (experimental, disabled by default)

This source adds a separate, fixed same-release APT installation worker. It is
not an Ubuntu release upgrader or arbitrary `apt upgrade` button, and it does
not install on the running appliance or enable a scheduled task. System Update
can ultimately show verified stages and a percentage only when completion is
observed. The existing `xcache-apt-refresh.service` remains index-only.

## Scope and trust boundary

- One exact root-approved transaction, at most 25 already-installed packages.
  Versions must strictly increase; no new dependencies, removals or downgrades.
  Kernel, boot, network, Docker, SSH, core OS and cache-related packages are
  refused by default. This is intentionally conservative, not a proof that
  other packages' maintainer scripts are harmless.
- The root operator reviews all package contents and exact versions, and must
  independently rehearse on an isolated matching VM, verify a usable independent
  console, verify snapshot recovery including independently mounted disks, and
  preserve a backup. A snapshot reference and explicit attestations are required;
  the worker does not itself control or verify a hypervisor's snapshot.
- The worker uses one reviewed Release/Release.gpg bundle and a pinned trusted
  publisher keyring. It verifies the signature with gpgv, exact codename and
  native architecture, release validity period, SHA256 of the referenced
  uncompressed Packages index and every selected .deb, size and dpkg metadata.
  Only valid signed indexes with Date and Valid-Until are supported; repositories
  without these fields or a matching uncompressed SHA256 entry are refused.
- No repository URLs, arbitrary commands, package names, versions, flags, or
  uploaded files are accepted from the web. The root-only bundle must be
  assembled from authenticated publisher metadata, not self-signed ad hoc
  outside the disposable fixture. Review the trusted publisher key fingerprint,
  archive scope, exact contents and signatures independently.
- Fixed offline APT_CONFIG, empty package index/cache, local signed-pinned .deb
  files, no remote downloads (only fixed local file/copy/store methods; private network in systemd), no removals, no global APT hooks, no automatic reboot.
  A simulation must match every reviewed upgrade and configuration exactly.
  The dpkg status digest is checked immediately before committing and again
  under APT's transaction lock in a fixed pre-invoke hook.
- Only a fully verified installed inventory with no dpkg audit errors can mark
  completion at 100%. Package scripts have no trustworthy linear percentage:
  verification, simulation, actual installation and result-check stages are
  indeterminate. Failure after invoking apt is recovery-required, not rollback.
  External snapshot restoration and local inspection are the recovery path.
  An interrupted active transaction leaves a durable marker and cannot retry.

## Root-only staged enrollment (after actual isolated VM rehearsal)

The source-only installer is never called automatically. The installer command
`install-os-upgrade-worker.sh --after-isolated-vm-rehearsal` (root) stages only
the fixed worker and systemd service. It never starts/enables the service.
The service is deliberately outside xcache-ops.service's restrictive sandbox
and does not broaden that sandbox. Package installation inherently requires
host filesystem writes. The worker's service is offline and opt-in.

Under `/var/lib/xcache-os-upgrade` (root:root 0700), place root-owned non-symlink
files:

```
bundle/Release
bundle/Release.gpg
bundle/keyring.gpg
bundle/Packages
bundle/debs/<approved lowercase sha256>.deb
approved.json
```

All subdirectories must also be root-only 0700 and files regular with no
group/other write permission, not hardlinks. Acquire the exact Release,
detached signature, publisher keyring and reviewed Packages file through
the approved signed archive; verify that the Packages path and digest appear
in the signed Release.

The approval keys are exactly (illustrative values, NOT a runnable plan):

```json
{
  "machine_id": "<current /etc/machine-id, 32 hex>",
  "os_id": "ubuntu", "codename": "<current VERSION_CODENAME>",
  "arch": "<native dpkg architecture>",
  "reviewed": 0, "expires": 0,
  "recovery": {
    "snapshot_id": "<verified independent snapshot>",
    "console_verified": true, "disks_verified": true,
    "isolated_rehearsal_verified": true
  },
  "status_sha256": "<current reviewed /var/lib/dpkg/status SHA256>",
  "release_sha256": "<Release SHA256>",
  "keyring_sha256": "<reviewed publisher keyring SHA256>",
  "packages_path": "<exact uncompressed path in signed Release>",
  "packages": [{
    "name": "<reviewed installed package>", "from": "<installed version>",
    "to": "<approved newer version>", "arch": "<package architecture or all>",
    "sha256": "<deb SHA256 from signed Packages>", "size": 0
  }]
}
```

Timestamp values must be actual epoch seconds for a fresh review and expiration
within one hour. For each .deb, use its exact signed SHA256 as filename and
signed size. Preserve the old status digest and baseline package inventory.
The worker locks out its own concurrent transactions, verifies the full signed
bundle and exact simulated plan, then consumes approval before calling APT.
APT takes its native locks; if another transaction changed dpkg status, the
pre-invoke hook refuses before dpkg. A fresh independent review is required
for each plan.

## Integration contract

Before launching, the agent must write an actor-bound, one-use activation file in its existing root-only state directory at `/var/lib/xcache-ops/os-upgrade-activation.json` with the exact approved plan SHA256, 32-hex operation ID and expiry within 120 seconds. The worker consumes this before starting, rechecks the digest before commit, and uses the same ID in durable progress. No web request provides package parameters. The only execution entry point is the fixed systemd unit
`xcache-os-upgrade.service`. An eventual authenticated admin route must require
same-origin protection, an actor-bound short-lived single-use nonce, explicit
typed confirmation and the already reviewed root plan; it must not start any
arbitrary unit, run any raw parameters or read a web-uploaded plan. Do not enable
the route until actual same-layout isolated-VM/OOB/snapshot rehearsal passes.
The script's `--status` returns JSON with `approval_present`,
`requires_external_recovery`, and `job` (phase, percent or null, timestamps,
result). The status file is durable, root-only; raw package command output and
root approval contents are never returned to the frontend. If the service is
inactive but a nonterminal status or active marker remains, report
recovery-required, not successful or automatically retriable.
The root console can inspect status; do not broaden xcache-ops permissions.

## Tests

GitHub CI executes a signed throwaway repository fixture in a disposable Ubuntu
container with one intentionally created test package. The rehearsal verifies
signature and exact metadata/hash refusal, rejected protected package and
missing recovery attestation, a real APT/dpkg version change 1.0→2.0,
unrelated inventory preservation, ignored global hooks, actual payload update
and one-use approval. It is not proof of host maintainer script behavior,
actual VM recovery, service continuity, or safe operation on a live appliance.
Those require the independent VM and external rollback rehearsal.
