# Network change release gate

The offline Netplan job runs inside a disposable Ubuntu 26.04 container. It
installs the distro Netplan package there, creates temporary isolated roots,
and invokes **only** `netplan generate --root-dir <temporary root>`. The
fixtures use RFC 5737 documentation addresses; no IP assignment, network
restart, `netplan apply` or `netplan try` occurs. Generated networkd files are
checked for DHCP/static address, default route and DNS. Duplicate stale
static settings must disappear when reverting to DHCP. The exact
`xcache-network.render_yaml` helper is tested when present (including
preservation of unrelated NIC bytes/DHCP6/optional/search). Standalone
rehearsal-only branches omit helper tests; integrated candidates must run
with `--require-helper`. Disk rollback is simulated with original bytes.

This is not a real runtime transaction rehearsal. A supported Ubuntu 26.04
**disposable test VM** with a separate recovery console and isolated private
virtual network must still establish all these gates:

1. Test DHCP4 with the exact current address/prefix, gateway and DNS, and
   ensure that address is reserved/excluded from other DHCP assignments.
2. Stage a full isolated YAML root and check real generation; reject
   ambiguously merged NIC definitions and unsupported topology. Do not rely on
   overlaying YAML arrays: Netplan merges sequences across files.
3. Snapshot the exact original persistent YAML bytes, ownership and mode.
   With root on the local VM console, test `netplan try` with confirmation
   and with timeout/cancellation separately; verify actual runtime IPv4,
   route and DNS and disk persistence. Never use a remote-only session.
4. Force a failed activation and a process interruption. Check that the
   original YAML is restored, the previous DHCP lease or static configuration
   works, and no stale static route/address/DNS remains. If runtime rollback
   cannot be verified, keep the recovery console and mark failure instead of
   claiming restoration.
5. On the isolated VM only, test reboot after success and after rollback
   to establish disk persistence; keep the management console available.
   No live server network change or automatic production rollout is approved
   by the offline job.

Netplan documents timeout/rejection rollback and SIGUSR1/SIGINT, but also
warns that rollback can fail and disk state must be verified before reboot.
See the official [Netplan try reference](https://netplan.readthedocs.io/en/0.106/netplan-try/)
and [Netplan generate reference](https://netplan.readthedocs.io/en/1.2.1/netplan-generate/).
