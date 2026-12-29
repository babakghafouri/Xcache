# Independent spare disk preparation (local console, explicit opt-in)

The current legacy and adaptive XCache layouts use one standalone XFS filesystem
at the cache mount. An independent ESXi VMDK cannot enlarge that filesystem.
The new independent disk workflow prepares and mounts a **separate spare**.
It does not enroll the spare into the cache, remove, shrink, or migrate any
existing volume. The web panel discovers standalone disks and stable identities. A fixed
administrator-only preparation job can be enabled only by separately reviewed
installation of the fixed dedicated systemd worker and root helper, and an exact
root-approved **remote** device. The existing maintenance agent does not gain
new kernel privileges, mount access, or writable system paths.
No remote formatting is enabled by default, including on legacy deployments.

## Review and rehearsal

Run the disposable CI test before considering a real installation. It creates
two new file-backed loop devices, forwards the bounded request through a
separate one-shot worker under the planned unit's security profile, partitions
and formats them as XFS and ext4, mounts through a temporary fstab, and verifies
host-namespace mount visibility after the worker exits and remount persistence. It must not
run on an appliance. The separate unit test covers protected system and cache
ancestry, approval and blank-device rejection. CI tests are not evidence of
production rollout or authorization to format any disk.

## After approved deployment, prepare an exact new standalone disk

1. In ESXi, add a **new disposable** VMDK; never detach the system or existing
   cache VMDK. Refresh Disks & Storage. Confirm the stable device identity and
   actual size independently using the hypervisor, local Linux console, and
   `lsblk -b`. Verify snapshot/recovery coverage and that all data on the new
   disk may be destroyed. Do not edit or hot-remove virtual disks during the
   operation. A missing stable by-id identity blocks preparation; do not guess
   a device path.
2. A root administrator reviews and explicitly installs the helper from this
   pinned source with mode 0755, root ownership, and no web/container access.
   It is **not auto-installed** by the appliance installer or legacy
   deployment. For remote operation, also install the exact reviewed
   `analytics/appliance/xcache-disk-prepare.service` in
   `/etc/systemd/system/xcache-disk-prepare.service` with root ownership, mode
   0644 and no overrides, then reload systemd. The unit is not enabled at boot;
   the agent verifies its exact content and rejects drop-ins. A failed/interrupted
   worker leaves the request or response in the root-owned management spool for
   local review rather than silently retrying an irreversible action.
   Create the approval in a root-owned, non-writable-to-others directory. The root-owned, mode-0600 file is
   `/etc/xcache/disk-preparation-approved.json` containing exactly the new
   by-id **basename**, size in bytes and chosen filesystem (XFS or ext4).
   For example, with deliberately illustrative values:
   ```json
   {"device_id":"wwn-0x1234567890","size_bytes":2147483648,"filesystem":"xfs"}
   ```
   To explicitly enable the same exact-device preview and typed confirmation
   in the web Maintenance panel, the root administrator must additionally add
   `"remote": true` to this approval. This does not bypass guard/identity checks.
   Omitting the flag allows only the local console workflow. The browser never
   sends an arbitrary disk path, size, or filesystem to the privileged agent.
   The exact approved disk must be unused, independently confirmed disposable,
   non-removable, writable and without partitions, holders, mounts or detected
   signatures. Unknown system/cache ancestry or device identity is a hard
   refusal. Root and boot/EFI/cache disks are protected, including their
   ancestors. Blank probes are not proof that there is no valuable raw data.
3. Either open Disks & Storage, refresh, and preview the approved spare. The
   administrator must type the complete displayed stable identity confirmation
   and explicitly confirm destruction; the actor-bound one-use authorization
   is revalidated by the helper. Or, at the local root console, run `xcache-prepare-disk preview` to verify the
   approval and get an expiring confirmation. Run `xcache-prepare-disk apply`
   within five minutes and type the complete displayed confirmation. This is
   irreversible partition/format, not a routine action. Only the exact fresh
   disk is partitioned (one GPT Linux partition) and formatted to the chosen
   filesystem. No force-format or signature-wipe options are used.
4. The helper adds an exact UUID-based, nofail/nosuid/nodev/noexec mount under
   `/mnt/xcache-prepared/<uuid>`, verifies the actual mount, and consumes the
   approval. It does not update the XCache objects limit or replace the active
   cache mount. Mount failure attempts to restore only the new fstab entry;
   the disk may already have been partitioned/formatted. Inspect state locally
   before any retry. No automatic teardown or wipe of a failed device.

## To increase cache capacity or remove a disk

For an existing, enrolled adaptive VMDK, expand the existing virtual disk and
use the verified XFS growth workflow. On legacy standalone XFS, growing or
switching the active mount requires a separately reviewed plan.

To combine independent drives, first migrate the standalone objects filesystem
to a reviewed expandable layout (for example LVM with a deliberately selected
resilience policy). This requires capacity planning, maintenance window,
quiescing all writers, verifying copy and UUID/mount configuration, boot/HIT
and TLS canaries, and preserving the original mount for rollback. Direct
striping, detaching, removal, or in-place XFS shrink are not supported. XFS can
only grow; shrinking requires moving data to a newly created smaller
filesystem. The new spare preparation helper does none of these things.
