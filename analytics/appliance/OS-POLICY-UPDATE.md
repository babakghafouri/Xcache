# Once-enrolled Ubuntu package update policy (source only)

The normal operator workflow is **System Update → Review → Install**, with a
separate **Kernel Update → Review → Install** action. A root administrator
enrolls the fixed publisher policy once on a matching isolated VM after
independent tested console/backup/snapshot recovery. No terminal enrollment
per routine release. Each prepared plan expires after 30 minutes and is bound
to the exact policy, current host package inventory and verified signed
downloaded files. Explicit review and typed confirmation are required for
each actual install. No automatic reboot, release upgrade, removal, downgrade,
or arbitrary caller-provided package/command/source. Production remains
disabled until genuine matching VM recovery rehearsal and root enrollment.

## One-time root enrollment

Install the fixed workers with `install-os-policy-worker.sh --after-matching-vm-rehearsal`
only after isolated matching Ubuntu host verification. This installer stages
the two network-capable read-only preparation services and one offline
installation service; does not execute updates or write any policy. It does
not change xcache-ops.service's sandbox. Create root-owned
`/etc/xcache/os-update-policy.json` with exactly these keys (illustrative, not
an approved policy):

```json
{
 "machine_id": "<current /etc/machine-id>",
 "codename": "<current Ubuntu VERSION_CODENAME>",
 "arch": "<native dpkg architecture>",
 "archive": "https://archive.ubuntu.com/ubuntu",
 "security": "https://security.ubuntu.com/ubuntu",
 "components": ["main", "restricted", "universe", "multiverse"],
 "keyring_sha256": "<reviewed installed Ubuntu archive keyring SHA256>",
 "recovery": {
   "independent_console_verified": true,
   "matching_vm_rehearsed": true,
   "restore_tested": true
 },
 "kernel": {"enabled": false, "boot_rollback_rehearsed": false}
}
```

Only official Ubuntu archive/security/ports hostnames and regional
`XX.archive.ubuntu.com` mirrors are allowed, signed by the pinned installed
Ubuntu archive keyring. The current OS release and machine ID must match.
The policy controls Ubuntu release, updates and security pockets only; no
PPA, external Docker/Netdata repository or arbitrary URL can be supplied by
the web. A change to keyring trust, distribution release, or recovery layout
requires separate administrator review, not a routine update. Ubuntu archive
keyring itself is explicitly deferred to that trust review.

Kernel remains separately disabled until genuine matching boot and rollback
rehearsal (including running and previous kernel retention, independent
management console, ESXi snapshot scope and recovery copies) is verified.
Only enable the kernel option after proof. Do not equate container fixture
success with host bootability.

## Per operation

The preparation service builds private APT configuration/list/cache
directories, uses the pinned signed Ubuntu archive, checks signed Release
pocket identity and validity, performs native same-release upgrade simulation,
selects installed routine targets (or kernel targets), resolves exact
dependencies with no removals, and downloads only the exact signed package
set. Routine update will defer kernels and archive trust updates; dependency
removals/downgrades or cross-scope dependencies refuse. If APT holds back
packages or a package cannot be updated without removals or another scope,
those are not represented as successfully updated. Third-party sources are
not part of this policy.

The offline apply service re-verifies current package database, plan digest,
publisher-derived package sizes/hashes, exact offline simulation and APT
native transaction lock pre-hook. Plan is consumed once. New dependencies
are permitted only when the exact verified simulation requires them, with
no removals or downgrades. All installed package versions/statuses before and
after are compared. Actual updates of core system components may restart
services or require reboot; the UI requires a maintenance window and
current independent recovery acknowledgment before installation. It never
automatically reboots, enables a schedule, or falsely reports rollback.

Kernel plan permits new versioned kernel image packages and corresponding
meta packages/dependencies in its own scope, requires verified currently
bootable kernel package, versioned image/initrd/modules, GRUB entry, available
root and boot disk space and EFI checks if applicable. It refuses to modify
the currently running versioned kernel and verifies old artifacts unchanged
and new versioned artifacts/GRUB entries after installation. No reboot is
performed; new kernel boot still needs deliberate separate operator action.
An unsuccessful or interrupted apply requires independent recovery, not
an automatic retry. Snapshot restoration is outside this worker.

## Browser/API and diagnostics

Fixed actor-bound one-use prepare/apply activation contains only action,
scope, exact policy/plan digest, job ID and expiry. No web caller can supply
package parameters. Systemd workers keep root-only durable phase, result and
journal; actual 100 percent is shown only when preparation or installation
was verified, not invented during apt downloads or maintainer scripts. Raw
package output is private root diagnostics. Stale activation or interrupted
installation blocks other privileged actions and needs local review.

CI exercises **real native APT** signed throwaway repository preparation,
download, same-release routine upgrade with a new signed dependency, exact
confirmation and offline install, preservation of unrelated package inventory,
a second review with the same enrolled policy, and a separate **synthetic**
kernel package install retaining old boot artifacts. Kernel fixtures are
deliberately not real bootable images; actual kernel boot/recovery and actual
Ubuntu appliance host continuity require the matching VM rehearsal.
