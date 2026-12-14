# Cache Servers, Cache Instances, and Remote Nodes

This page defines the objects that the XCache administration console must keep separate. The distinction prevents a mounted directory, an HTTP cache endpoint, and a separately managed host from being shown as if they were the same machine.

## Core objects

| Object | Meaning | Identity |
| --- | --- | --- |
| Datasource | A named cache-root and log-root pair that the Manager can read. Multiple datasources can be processed independently and aggregated in the existing dashboard. | The datasource name is the durable identity in the current configuration model. |
| Cache instance | A LANCache HTTP service that receives client cache requests. A service may be advertised through one or more IP addresses, including round-robin DNS answers. | A future enrolled instance uses a persistent opaque cache-instance ID. An IP address is only an endpoint. |
| Remote node | A separately managed host or agent that reports its own health and the cache instances and capabilities it can observe. | A persistent opaque node ID created during enrollment. Hostname and endpoint can change without changing this ID. |

These objects do not have a one-to-one relationship:

- One remote node may host more than one cache instance and more than one mounted volume.
- One cache instance may be reachable through several IP addresses. Those addresses are not separate nodes.
- A datasource describes paths visible to the Manager. It is not proof that the Manager owns the host that writes those paths.
- A datasource-to-instance or datasource-to-node association must be explicitly configured or verified. Never infer it solely from a matching directory name, IP address, hostname, or DNS answer.

The existing Multiple Datasources documentation remains the source of truth for pairing cache and log directories and for the durable datasource-name rule.

## Existing Manager contracts

The current DatasourceService loads named path pairs from configuration, auto-discovers eligible pairs, or falls back to the legacy single-path configuration. Its datasource name is durable: moving or temporarily disabling a datasource must not silently create a new identity.

The existing ILancacheServerLocator discovers the IP address or addresses expected to serve cache traffic and verifies candidates with GET /lancache-heartbeat and the X-LanCache-Processed-By response header. That check answers, “Does this endpoint behave like the LANCache HTTP service?” It does not authenticate a remote management agent, identify a physical host, enumerate remote disks, or authorize management actions.

The current locator must therefore remain a cache-service discovery contract. It must not be presented as a remote-node registry or as proof that an independently managed node is healthy.

## Stable identity rules

1. **Datasource:** preserve the existing configured name as its durable identity. A path can move and a datasource can be disabled without changing the name. A path, mount point, IP, or display label must never become its primary key.
2. **Remote node:** create a cryptographically random UUID once during enrollment and persist it in the agent's durable state. The Manager stores the same ID. Reinstalling an agent without its identity is a re-enrollment event, not an automatic continuation based on hostname.
3. **Cache instance:** assign or accept a persistent opaque UUID when an instance is enrolled. If an endpoint has not supplied a verifiable instance identity, show it as discovered but unpaired; do not manufacture a physical-node identity from its IP.
4. **Mutable metadata:** hostname, site label, endpoint URL, IP addresses, software version, and observed capabilities are attributes, not identity.
5. **Relationships:** store explicit links between node IDs, cache-instance IDs, and datasource names, including who created or changed the link and when.

## Proposed read-only node protocol

The first remote-node release is observational only. It must not provide remote cache clearing, restart, configuration mutation, shell execution, file deletion, or other destructive controls.

The proposed versioned HTTPS API is:

| Method | Path | Purpose |
| --- | --- | --- |
| GET | /xcache/v1/health | Node identity, agent version, protocol version, uptime, and current health state. |
| GET | /xcache/v1/capabilities | Versioned list of supported read-only observations. |
| GET | /xcache/v1/cache-instances | Cache-instance IDs, verified endpoints, and their current read-only status. |

Every response must include the node ID, protocol version, agent version, and server-generated observation timestamp. Unknown protocol versions or fields must fail closed for unsupported features while leaving basic inventory visible.

A health response should include a health state and uptime. A capability record should include a stable capability key, schema version, scope, and state. A cache-instance record should include its persistent ID and verified endpoint references. Responses must be bounded in size and time; the Manager must not accept arbitrary URLs or arbitrary file paths supplied by a node.

### Enrollment and certificate lifecycle

1. An administrator creates a short-lived, single-use enrollment challenge in the Manager and explicitly selects the node's approved management network and endpoint.
2. The agent generates its private key locally and submits a certificate signing request. The private key never leaves the node.
3. The administrator verifies the node identity and certificate fingerprint before the Manager issues or trusts a client certificate.
4. The Manager binds the certificate to the persistent node ID and the approved endpoint. Enrollment must not be completed from a hostname or IP address alone.
5. Rotation uses a new certificate while the old certificate remains valid only for a bounded overlap window. After the new certificate is verified, the old certificate is revoked. A suspected compromise triggers immediate revocation and explicit re-enrollment.
6. Private keys and enrollment challenges must not be written to source control, ordinary application logs, or plaintext configuration. Store key material in an OS-protected secret store or a dedicated certificate store with restrictive access.

Mutual TLS is required for every post-enrollment node request. Use TLS 1.2 or newer, verify the certificate chain and node binding, and reject redirects. The Manager must authorize the account holder before enrollment, revocation, endpoint changes, or relationship changes.

### Endpoint validation and SSRF controls

- Accept only an HTTPS origin with a valid host and an explicitly approved port. Reject URL user information, query strings, fragments, and arbitrary paths.
- Require an administrator-approved management-network allowlist. Private IPv4 and IPv6 addresses are permitted only when they fall inside the approved ranges. Reject loopback, unspecified, multicast, link-local, and public-routable destinations by default.
- Resolve hostnames before connecting and validate every resolved address. Pin the approved address for the request so DNS rebinding cannot redirect a previously approved node to an unapproved target.
- Do not follow HTTP redirects. Revalidate the endpoint after any administrator edit or DNS change.
- Use fixed protocol paths, short connection and response timeouts, response-size limits, per-node rate limits, and bounded concurrency.
- Never let a node-provided URL, hostname, path, or redirect become a server-side fetch target.

## Heartbeat freshness and explicit states

Store the last probe attempt and last successful authenticated heartbeat separately. Freshness is calculated from the last successful heartbeat, not from DNS resolution, TCP connection, or a node's self-reported timestamp.

| State | Meaning |
| --- | --- |
| Unknown | The node has never completed a valid authenticated heartbeat, its identity is not trusted, or no usable observation exists. |
| Healthy | The last authenticated heartbeat is within the configured fresh window and the latest probe succeeded. |
| Delayed | A previously verified node is outside the fresh window but still within the configured stale threshold, or the latest probe failed while the last success remains recent. |
| Stale | No valid authenticated heartbeat has been received within the configured stale threshold. |
| Disabled | An administrator has intentionally disabled monitoring for this node. |

Initial defaults may use a 15-second probe interval, a 30-second fresh window, and a 120-second stale threshold; these values must be configurable and covered by deterministic clock-based tests. The UI must display the last successful observation time and a safe failure category. A failed probe must never erase the last known good timestamp. Node clock skew is a diagnostic warning; the Manager's receive time remains authoritative for freshness.

Unknown and stale are first-class states, not green success states and not empty strings. A missing agent, denied certificate, timeout, DNS failure, and unsupported protocol must remain distinguishable.

## Capability reporting

Capabilities are advertised individually and versioned. Initial read-only examples:

| Capability key | Observation |
| --- | --- |
| cache.stats.read | Request and cache-status counters, with their measurement semantics. |
| disk.capacity.read | Filesystem total, used, and available bytes for a verified mount. |
| disk.health.read | Mount presence, read-only state, inode availability, and supported I/O health. |
| cdn.inventory.read | Provider/service inventory and mapping freshness, without exposing credentials. |
| telemetry.flows.read | Bounded, privacy-reviewed flow summaries. |
| alerts.history.read | Read-only alert state and history. |

Each capability must report supported, unavailable, denied, or unknown. Unsupported capabilities are omitted from actions but remain visible as unsupported; permission failures must not be shown as healthy. The first release must not advertise write capabilities.

## Administration UI requirements

The Cache Servers view must show remote nodes separately from datasources and cache instances. Each node row should include its friendly label, abbreviated node ID, approved endpoint, software/protocol version, heartbeat state, last successful observation, and capability summary. A detail view may show linked cache instances and datasources, but each relationship must be explicit and traceable.

The UI must distinguish discovered endpoints from enrolled nodes. Multiple IP addresses for one cache service must not create duplicate node cards. Stale, unknown, denied, and unsupported states must remain visible and filterable. The first release is read-only: do not show restart, clear-cache, delete-file, shell, or configuration-write controls.

## Delivery boundary

This document defines the A1 architecture and A2 authenticated read-only protocol design. It does not claim that remote-node enrollment, an agent, mTLS, or a remote-node registry has been implemented. Those require separate code, migration, authorization, security, and integration-test work before the UI can report a remote node as enrolled or healthy.
