# XCache Console

Optional keyboard-driven terminal user interface for the XCache adaptive
appliance. It uses Python 3's standard-library curses module, not a web or
SSH proxy. The green/white status view displays a numbered, boxed menu,
aligned service/container status tables, and resource bars for CPU load,
RAM and enrolled XFS capacity. Running/Healthy is green, Active blue/cyan,
Stopped/Failed red, and transitions amber; textual labels also convey status.
CPU is one-minute load normalized by logical CPUs, not utilization; values
over 100% indicate excess load. Unknown measurements show as unavailable.
The full overview fits terminals of at least 80 columns by 24 rows; smaller
windows show a compact overview down to 46 columns by 12 rows. BBR and fq
status, RAM/swap and sample time reflect the host readings on refresh. It can
show bounded, credential-redacted cache/Analytics/maintenance/kernel journals.

## Install on an approved appliance

Review the exact tested commit first. From its checked-out repository:

```bash
sudo bash appliance/console/install.sh --install
```

This enables automatic launch for **root** on interactive Bash SSH logins.
To also enable a named, existing local operator account:

```bash
sudo bash appliance/console/install.sh --install xcache
```

An operator without root privileges can view accessible status/logs but cannot
change services from the console. To administer using the host's existing
sudo policy, exit to the shell and run `sudo /usr/local/sbin/xcache-console`.
The installer does not grant passwordless sudo, modify sshd, expose a port, set
a login shell, change any container, or restart/reboot the server.

Reconnect to the appliance using an interactive SSH terminal (PuTTY is fine).
The console launches from a managed Bash profile hook, not a forced command.
The hook checks interactive shell flags, SSH TTY and stdin/stdout TTY, TERM,
selected account and a launch-once guard, and returns to a normal shell when
the console exits. Noninteractive commands, SCP/SFTP, forced commands, and
non-SSH sessions do not launch the console. **Q or Esc** exits at the main
menu; run `/usr/local/sbin/xcache-console` to open it again. For a one-time
bypass, set `XCACHE_NO_TUI=1` before sourcing the hook; the console never
replaces/execs the normal shell. If the terminal is too small, enlarge it.

## Controls

- `1`: read-only status details.
- `2`: choose a log, scroll with arrow/PgUp/PgDn, refresh with R.
- `3`: choose a fixed, named service restart. Type **RESTART** to confirm.
- `4`: reboot the appliance. Type **REBOOT** to confirm. Only perform this in
  an approved maintenance window. The SSH session normally disconnects.
- `R`: refresh live resource/service state. `Q`: return to the shell.

An accepted systemd restart/reboot request is **queued in systemd**, not a completion
claim. Named Analytics container restarts run the fixed Docker restart command
and report only its exit result; health still requires verification. Refresh to verify actual state; the console does not imply a failed or
unavailable service is healthy. Cache restart coordinates the cache and
Analytics service units. Actions require effective UID 0; no arbitrary
commands, disk formatting, credential access, or DNS cutover are exposed.
Log views are limited to fixed paths/units, 80 lines and 64 KiB of collected
output; query strings/control characters and credential-like lines are
suppressed. Private network information may still appear in administrator
logs, so keep the console private.

## Rollback

```bash
sudo bash appliance/console/install.sh --uninstall
```

Only its managed files are removed. Existing shell startup configuration,
SSH service, sudo policy, analytics, cache objects and database stay intact.
If an existing unmanaged target/profile/configuration file conflicts, the
installer refuses to overwrite it. No reboot is needed for either workflow.

## Tests

```bash
bash -n appliance/console/install.sh
bash -n appliance/console/login.sh
python3 -B -m unittest discover -s appliance/console/tests -v
```

The tests cover root gating and literal operation allowlist, confirmation
cancellation, failed/unknown service state, mounted-disk gate, bounded log
output, redaction, noninteractive shell guard, a real pseudo-terminal curses
session (full, compact and tiny terminal dimensions), real resource labels
and color escape sequences, and an isolated profile-hook fixture returning to shell. Tests never
restart a real service or reboot a machine. Pilot login on the approved
Ubuntu VM remains a separate deployment check.
