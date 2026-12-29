# Opt-in remote shutdown

The Maintenance → System panel's Shut down button is only enabled when a compatible host agent is installed, the corresponding legacy/adaptive startup protection is verified, and root has deliberately opted in to remote shutdown.

**Before enabling**, test independent power-on access (ESXi, iLO or physical console), review the startup guard, cache storage mount and service restart/startup policy. The operation stops all services and the web dashboard. Do not opt in if the host cannot be powered on independently.

A root administrator who has verified recovery may set the exact root-owned marker:

```sh
sudo install -d -o root -g root -m 0755 /etc/xcache
printf '%s\n' 'XCACHE REMOTE POWEROFF: OOB RECOVERY VERIFIED' | sudo tee /etc/xcache/remote-poweroff-approved >/dev/null
sudo chown root:root /etc/xcache/remote-poweroff-approved
sudo chmod 0600 /etc/xcache/remote-poweroff-approved
```

This does not shut down the machine; no web route creates this marker. Remove it as root to disable shutdown. The agent rechecks the marker and guard at challenge, acceptance and worker execution. Existing maintenance operations serialize; shutdown needs a secure management-origin operator, exact one-use actor-bound 60-second nonce, typed SHUTDOWN and explicit independent recovery acknowledgement. Worker command is fixed `systemctl --no-block poweroff` with no arguments from the browser. The agent persists the queued and shutdown_requested states before sending the command. A request accepted by systemd is not proof of actual power loss; the next agent startup records an interrupted request and whether the boot ID changed. No autonomous or timed shutdown, no automatic power-on, and no actual system power-off is executed in tests.
