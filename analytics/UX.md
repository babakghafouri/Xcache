# XCache NOC UX
Reference: https://github.com/SecOps-7/MikroDash/tree/a9665138a0410cd45647613e7d55530097c4f0df
Reviewed DESIGN.md, web/public/app.css, web/public/css/dashboard-grid.css and web/src/pages/dashboard.ts.
Implementation is independent React, not a port of the MikroDash Go/TypeScript application.
- Near-black field, subtle blue/green glows, dense bordered cards, cyan controls, green HIT, cyan upstream, violet other.
- Vazirmatn for Persian, local JetBrains Mono for technical values; no CDN.
- Right-side collapsible navigation for RTL, mobile navigation grid, keyboard focus, scroll-contained tables.
- Responsive overview grid; no drag/resize editor or palette picker yet.
- Live stream uses existing reconnect behavior; no fake connection status.
- Existing manager is untouched. Separate analytics login, port and data volumes.

## Apps Usage parity pass
Default page is the light LTR MikroDash Apps Usage layout: compact top bar, four metrics, orbit ring, service tiles, actual per-service sparklines, sortable table, category/search controls, detail dialog and persisted theme. Original Persian pages remain accessible from the XCacheDash / LANCache menu. Router Rx/Tx is deliberately replaced by measured HTTP HIT/MISS+; no router rule management or synthetic data. Category client counts are not added across services. Source: MikroDash page-apps.html, apps.ts, app.css, DESIGN.md at a9665138a0410cd45647613e7d55530097c4f0df. CI runs a Chromium smoke test with real fixture traffic and uploads light/dark/mobile screenshots.

## Unified dashboard pass
Shared MikroDash-style topbar, navigation, theme and period controls on all five pages. Default overview follows the reference: wide traffic chart and delivery-rate meters, requests/top clients, cache-efficiency segmented gauges, logical flow, country groups and service ring. Existing detailed KPI/service table, IP/subnet filters, sessions and live log controls retained. Client cards explicitly describe page-scoped totals; country summary aggregates only the top 100 location/ASN groups. No router CPU/RAM, ping, WAN utilization or fabricated topology. Persian labels remain in detailed tables and controls. Fixed responsive grid, not the upstream drag/resize editor.

## XCC capability extension
The approved MikroDash-inspired shell, theme, navigation and dashboard card layout stay in place. The XCC-style 30-day report reuses the existing ClickHouse aggregates for KPI, service and subscriber-network summaries; its Print / Save PDF action uses the browser's native print dialog, so Chromium can save the report as a PDF without adding a PDF runtime dependency. The overview also shows the last request within the selected analytics range. Metrics remain log-derived: the report does not imply live transfer progress, a cache file inventory, integrity verification, or monetary savings.
