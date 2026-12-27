# XCache physical console (optional tty1 kiosk)

The VM's local VGA/VMware tty1 can show an **unauthenticated, read-only**
appliance overview after boot. This is intentionally not the privileged SSH
console: it displays aggregate CPU load, memory, object disk capacity, BBR and
fixed service states only. It never displays logs, subscriber addresses,
credentials, configuration, object names or Docker inspection.

- `1` or `R` refreshes the display.
- `7` leaves the read-only screen and opens the ordinary Linux username/password
  prompt. Linux/PAM authentication, authorization, user shell and sudo policy
  remain unchanged. After the authenticated user logs out, the existing getty
  service starts the kiosk again.
- Other keys do not access privileged actions. If the screen exits or fails,
  the launcher falls back to the same authenticated login prompt.
- SSH, other virtual terminals (for example Ctrl+Alt+F2) and serial console
  configuration are not touched.

## Enable only on a reviewed test appliance

Install the reviewed, kiosk-compatible XCache Console first:

```bash
sudo bash appliance/console/install.sh --install
sudo bash appliance/kiosk/install.sh --install
```

The installer stages only a tty1-specific getty service override; it does not
disconnect sessions, restart getty, or reboot. Verify separate working SSH
access and ordinary login on another virtual terminal before rebooting in an
approved maintenance window. The standard Ubuntu getty unit and its restart
policy are retained. The installer refuses custom getty units, existing
foreign drop-ins, unsafe or unmanaged target files, and missing console
support.

The fixed root launcher demands actual tty1 and drops UID/GID to a locked
non-login system account, clears supplementary groups and all capabilities,
sets no-new-privileges, and calls the reviewed `xcache-console --kiosk`
entry point. That mode executes the separate read-only renderer, not the
SSH menu. It is not root autologin and gives the kiosk no Docker access or
sudo path. On exit the root launcher calls agetty and ordinary /bin/login
with no auto-login/preauthenticated options. No password is stored by the
kiosk; the normal OS login verifies credentials. An operator must authenticate
to the OS before using privileged management functions.

## Rollback

```bash
sudo bash appliance/kiosk/install.sh --uninstall
```

This removes only managed kiosk files and reloads systemd. The locked
dedicated system account remains; no sessions are terminated. Normal tty1
login returns at the next boot. Other virtual terminals and SSH remain
available.

## Validation boundary

Tests exercise parsing, no-root/no-tty direct entry refusal, a real curses
PTY read-only renderer and installer/rollback with mocked commands. They
do not modify a real getty or authenticate on a live VM. Actual physical
tty1 boot, PAM login, logout returning to kiosk and fallback to normal
login must be manually validated on the isolated VM before production.
