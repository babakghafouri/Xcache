# Consolidated XCache release candidate — scope and audit

## Source history

This candidate combines two tested source snapshots as a merge commit with both parents intact:

- `feature/xcache-appliance-operations` at `680e1f5df3e7cae91d6ae1f5a40250ae2714a1f6`: Analytics, Add Card, ASN Usage, DB-IP fallback, XCache Maintenance and secure host operations. Analytics Python, JavaScript and Chromium/Compose validation passed at that head; the isolated pilot received the graphical revision without restarting other services.
- `feature/xcache-adaptive-appliance` at `45fb45c0191938e8a7caa8da46bd012d41ca4021`: installer, boot-time resource profiles, pinned cache composition, systemd services and appliance CI validation.

Their common ancestor is `3236e85764998e2781c3d454d61b7ffa5461027e`. The two source histories and all other remote branches are retained. The merge required no conflict resolution; release-specific changes are documentation, targeted ignore rules and validation of the combined installation contract. Nothing is merged into or deployed from the default branch by this candidate.

The complete candidate additionally merges `feature/xcache-terminal-console` at `ef2c2de517dc9aeee823eee2dd138ef7a4ec2bc9` and `feature/xcache-configuration-restore` at `f9519de7910ca444235f5be1a7600597eae22da3`, with both parents intact. The pilot verified real interactive SSH login, Q returning to the shell and noninteractive SSH bypass; the independent Maintenance revision verified real backup and limited same-host restore. Consolidation adds documentation and ensures Analytics CI also validates the complete branch. These are isolated pilot checks, not a clean-install, portability or production throughput certification.

The next product candidate retains three further exact source histories through merge commits: polished console `0ac73b2b20dbe1318095dce8b964126d7404bb6d`, guarded Storage Manager `9ca8aa0e52a5bdd00df36b126c46781a2e2d4f65`, and experimental Live Insights `79864a090e7061c798b32f69dbbb31ba84ce8845`. The console conflict was resolved by retaining the polished layout while integrating the fixed Storage key, installer and helper unchanged; an integrated PTY fixture verifies the fixed helper path and return. Live Insights files are taken exactly from the tested head. No default branch merge, live deployment, new-device assignment, formatting or destructive storage migration is performed by this consolidation.

The guided candidate retains the reviewed authenticated source base `6864ee1a9818a53cd119f694c9de499f5779a98e` and three separately tested feature histories: semantic console/kiosk colors and display aliases `3a9a4123312d3bacff533f12632a491b8de72eb8`, automatic appliance-scope network/cache device telemetry `7f92623101ef4035e3251afa5b3e9185c8a7f373`, and guided storage management `952fab026c8a80ab2a698ca7264f1042a0578c2d`. The merge uses disjoint source changes, retains graphical login/password/session contracts, and enables exact-head Analytics CI for this branch. A dedicated storage rehearsal runs on disposable CI loop devices only; the management menu does not provide independent-disk assignment, live migration, formatting or reclaim. No production deployment, credential change, default merge or branch deletion is performed by this consolidation.

The stock-bridge candidate preserves the authenticated product base
`7f435559f719558dcb6b2bd69d48c6fd6bcf81c3`, integrates the independently
reviewed self-loop guard source `c9adab99ec8bd8944c27d9cd9dcb98ca7f423966`,
and changes only the cache Compose network default, startup protection
ordering, restore compatibility and related tests/docs. Existing adaptive
CPU/RAM/profile, cache volumes, Analytics networks and management proxy are
preserved. A retained legacy host-network archive is preview-only. There is
no default merge or live deployment.

## Code layout and deliberately retained files

| Area | Purpose | Disposition |
|---|---|---|
| `appliance/` | Clean Ubuntu installation, host tuning, cache and Analytics service prerequisites | Unified entry point for this product |
| `analytics/` | Independent HTTP analytics, collector/database/backend and MikroDash dashboard | Keep, with existing tests |
| `appliance/console/` | Optional SSH TUI, installer, login hook and tests | Keep separate; explicit administrator opt-in |
| `analytics/appliance/` | Opt-in privileged host agent and safe maintenance deployment/backup procedure | Keep separate from default base installation |
| `Api/`, `Web/`, `rust-processor/`, `Tests/`, `docs-site/`, root Docker/Compose and historical documentation | Existing upstream manager application, baseline tests and reference materials; not the deployed pilot stack | Preserve, not unused merely because this pilot uses the independent analytics implementation |
| `LICENSE`, `TRADEMARK.md`, `CONTRIBUTING.md`, upstream-source metadata and notices | Upstream legal and contribution terms | Preserve without change |

The two appliance directories have distinct responsibilities; flattening or deleting one would break install and operations paths. The root Compose file is for the inherited manager; the pilot uses `appliance/compose.yaml` and the explicit Analytics Compose files. Documentation now distinguishes them.

No tracked source or tests were removed. The older Debian/ISO, Apple, storage, release-gate, preflight, DNS and other feature branches were identified as separate historical or candidate work; their unique changes were not verified in this pilot and are not included or deleted here. They need a separate comparison, not a bulk branch removal.

## Generated/local data boundary

The merged clean scratch checkout had no unrelated untracked files. Runtime files are generated on the appliance, not stored in Git: `.env` and relay secrets, machine/storage IDs, cache objects, logs, database/state volumes, licensed local MMDB files, and configuration backups. The existing analytics ignore rules cover local `.env`, MMDBs and generated frontend/test caches. The release adds scoped appliance ignores for generated `.env` and Python bytecode and an explicit root exception for source scripts under `appliance/bin/` (the generic inherited bin ignore would otherwise hide newly added source scripts).

Temporary dependency caches and generated build/test artifacts used during validation are not shipped. No existing server data, backup archive, user keys or customer records are included in this repository.

## Validation boundary

The unified candidate triggers Analytics unit/browser/Compose checks, adaptive installer syntax and combined Compose validation, and the inherited manager regression jobs. An actual clean-VM installer rehearsal, load/soak tests, and approved production deployment remain separate gates. Green CI does not authorize migration of subscribers, DNS/router changes, or deletion of other branches.
