# Apple Content Cache — Admin98 integration

## Goal
Integrate Apple Content Caching management into the existing Xcache NOC dashboard, without changing subscriber DNS, MikroTik, Cisco BRAS, NAT, routing, or the production Lancache path.

## Current implementation work (staging only)
- Added a dashboard management panel for Apple Content Cache settings and registered Mac nodes.
- Removed the Pro-only UI restriction in the staging panel.
- Added frontend POST helper for enrollment requests.
- Added backend Apple Cache settings, enrollment, node registration, settings retrieval, and heartbeat API support.
- Added a dedicated Nginx route for `/api/apple-agent/` that disables dashboard Basic Auth only for the agent route and forwards the Bearer Authorization header.
- Frontend and backend staging Docker images built successfully on 2026-12-23.
- Production dashboard and production containers have not been replaced by this work.

## Important implementation boundary
The dashboard and enrollment API do not themselves install or run Apple's macOS Content Caching service. A separately implemented, signed/notarized macOS agent and its installation/upgrade lifecycle are still required before a Mac can be considered operational. Do not claim active cache service based only on a registered node.

## Safety and deployment constraints
- Keep the work on this feature branch and use pull requests.
- Do not publish enrollment tokens, bearer tokens, passwords, private keys, or server secrets in Git.
- Do not start a staging collector against production access logs.
- Use an isolated staging ClickHouse database and volume; never reuse production volumes.
- Bind staging dashboard to loopback or a protected test interface.
- Do not change production Nginx, DNS, MikroTik, Cisco BRAS, NAT, routing, or subscriber settings.
- Do not merge/deploy to production until the isolated runtime and API tests pass and the owner approves.

## Next steps
1. Inspect and reconcile the staging source against this repository's actual project layout.
2. Commit the real implementation files (not generated secrets or local environment files).
3. Add CI checks for the repository's actual frontend/backend build commands.
4. Start isolated staging ClickHouse + backend + frontend only; no collector.
5. Test settings read/write, enrollment token expiry and one-time use, node registration, agent bearer authentication, and heartbeat.
6. Implement and test the macOS agent on supported Apple hardware/macOS versions.
7. Open a PR, review all changes, then obtain explicit production deployment approval.

## Verified build artifacts (local server)
- `xcache-apple-staging-frontend:test`
- `xcache-apple-staging-backend:test`

These are local Docker images, not published registry images.