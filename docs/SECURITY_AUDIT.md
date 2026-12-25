# XCache Security Audit

**Scope:** Read-only repository review of the infrastructure baseline, workflow configuration, the storage discovery PR, and related deployment configuration. This is not a formal penetration test or a complete secret scan.

## Findings

### HIGH — Docker API socket mounted into the manager container

The sample `docker-compose.yml` mounts `/var/run/docker.sock` into the manager container. Access to an unrestricted Docker daemon socket is effectively host-root control: a compromised manager process could create privileged containers or mount host filesystems.

The comments identify the socket as required for container log rotation and Steam prefill, but the volume is enabled unconditionally in the sample. It was not removed because doing so could silently break those existing features.

**Recommended mitigation:** provide a separately documented socket-proxy profile with an allowlist of required Docker API operations, or make the socket mount an explicit opt-in deployment overlay. Validate log rotation and prefill before changing the default.

### MEDIUM — Privileged automation in bootstrap workflow

The bootstrap workflow requires `contents: write` because it imports a pinned upstream snapshot and pushes repository refs. This permission is broader than validation workflows, which now use `contents: read`. Keep the write-capable workflow restricted to its main-branch condition and review changes to it carefully.

### Positive controls observed

- Validation workflows declare `contents: read`.
- Checkout steps in validation workflows use `persist-credentials: false`.
- The storage agent compares bearer tokens using constant-time equality and rejects an empty expected token.
- Storage discovery commands are passed as argv (not interpolated into a shell command) and use a five-second timeout.
- Storage discovery and LVM inventory are read-only; the API explicitly reports `storage_mutations_enabled: false` / `mutation_enabled: false`.
- The sample Compose mounts cache and logs read-only.
- The storage eligibility policy treats missing evidence as UNKNOWN rather than safe.

## Coverage limitations

- No claim is made that every repository path has been secret-scanned.
- No dynamic penetration test, container escape test, TLS deployment test, or full dependency vulnerability report was completed.
- Authentication and authorization across every frontend/API route still require a dedicated route-by-route review.
- No production credentials or tokens were accessed or printed during this audit.

## Required follow-up

1. Isolate Docker socket access with a narrowly scoped proxy or opt-in overlay.
2. Run secret scanning and dependency auditing on every active branch, not only the infrastructure baseline.
3. Review authentication/authorization and CORS behavior end-to-end.
4. Verify service user, Linux capabilities, filesystem permissions, TLS and firewall defaults in the Debian 13 appliance VM.
