# Iran province map attribution

Province paths are a subset of the generated SVG geometry from Hamid Yarali's [Interactive-Map-of-Iran-v1](https://github.com/HamidYaraliOfficial/Interactive-Map-of-Iran-v1), source `data/geo.js`, blob SHA `6fe4567042482583099727866a04bb8872b676d0`. The generator `tools/build_geo.py` (which uses Natural Earth `ne_10m_admin_1_states_provinces`) was inspected; the source describes Natural Earth data as public domain. See [Natural Earth terms of use](https://www.naturalearthdata.com/about/terms-of-use/) and [10m admin-1 data](https://www.naturalearthdata.com/downloads/10m-cultural-vectors/10m-admin-1-states-provinces/). We extracted only the 31 province paths and original viewbox from the MIT-licensed geometry file; no other UI or code was copied. The path identifiers are geometry keys and are not assumed to be current ISO subdivision codes. The map is a simplified administrative illustration, not intended for navigation or to establish borders; it does not mark subscriber locations.

The metrics are existing local cache-log observations and approximate local city-database enrichment; no ASN/RDAP location inference or new external API calls. GeoIP records with unknown or unrecognized region stay unassigned. The endpoint groups by observed IP, with a top-15,000 cap; metrics represent listed traffic only. DB-IP Lite attribution already applicable to the local city database remains unchanged.

## Upstream MIT license

MIT License

Copyright (c) 2026 Hamid Yarali (حمید یارعلی)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
