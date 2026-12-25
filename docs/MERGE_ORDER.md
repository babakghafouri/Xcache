# XCache Recommended Merge Order

No merge has been performed. This is the dependency-aware proposal based on the live PR graph observed on 2026-12-25.

1. **PR #1 — Analytics/MikroDash → main.** Review and merge only after owner approval. It is the shared analytics foundation and its exact-head checks pass.
2. **PR #5 — frontend/API preflight → Analytics branch.** Refresh its base against the current Analytics head, re-run the full analytics CI, then merge into the Analytics line.
3. **PR #9 — XCC Control Center → Analytics branch.** Resolve dirty conflicts with the post-PR #1/#5 line explicitly, preserving both analytics API behavior and the XCC additions. Re-run baseline, analytics, eviction, frontend and backend checks.
4. **PR #19 — Live Telemetry → XCC branch.** Keep as a child of PR #9. It has green exact-head CI, but do not merge until PR #9's base is reconciled and PR #19 is retested on that base.
5. **PR #17 — DNS Engine.** Keep as an independent workstream. Rebase against the validated Analytics line, resolve shared auth/workflow changes, and validate before proposing integration.
6. **PR #16 — ISP Storage Engine → monolithic single-node.** Review and complete the draft; validate destructive-operation guards and Debian compatibility.
7. **PR #15 — Apple/Microsoft integrations → storage-engine line.** Rebase from the current PR #16 head and resolve its dirty state. Validate actual platform integration in supported lab environments; CI alone does not prove Apple Content Cache or MCC operation.
8. **PR #10 and #11 — Appliance foundation/productization → infrastructure.** Compare their overlapping bootstrap, firewall, storage-agent and compose changes. Consolidate duplicate work before merging either sequence.
9. **PR #13 — Debian 13 installer → PR #11 productization.** Keep after #11 and test ISO installation/first boot in disposable VMs.

Do not merge PR #9, #15 or #17 while GitHub reports dirty. Do not combine DNS, appliance or storage changes into the Analytics/GeoIP branch simply to reduce PR count.
