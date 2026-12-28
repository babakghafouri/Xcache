# XCache SNI self-loop protection

A DNS answer for an origin TLS name can point back at the cache itself,
including an address assigned locally or a public address hairpinned by
a router/NAT. The cache's SNI proxy can then initiate another TCP 443
connection to itself, leading to recursive connections and exhaustion.
This optional guard prevents **only** those cache-to-self TLS connections.
It does not change DNS, routing, firewall rules outside the dedicated
table, subscriber traffic, or the selected networking mode.

## Scope and preflight

The helper reads the actual XCache monolithic Compose project and Docker
network. Mixed/shared/unknown networking is refused.

- Host networking: a dedicated nftables inet output chain at priority -5
  rejects only outgoing TCP destination port 443 when Linux's route
  lookup reports the destination is local (`fib daddr type local`) or
  the exact address is in the explicit public NAT alias sets. The dynamic
  route lookup follows current local IPv4/IPv6 addresses, not a hardcoded
  interface or address. This is appropriate for the dedicated appliance's
  wildcard SNI listener. If another unrelated local service also uses
  TCP 443, do not enable host-mode protection without separating that
  service; outbound access to local TCP 443 is deliberately rejected.
- Default Compose bridge networking: a separate inet prerouting chain
  at priority -110 (before Docker destination NAT) drops only TCP 443
  from the verified cache bridge and verified source address to a local
  destination or configured NAT alias. It does NOT block host output,
  unrelated Docker bridges/sources, incoming subscribers, or other ports.
  The running endpoint is narrowed to the exact IPv4/IPv6 address. Before
  cache force-recreate, the helper allows only the already verified
  **exclusive** monolithic default Compose bridge's IPAM subnet, covering
  a newly assigned endpoint without a startup gap. After start it tightens
  again. This fallback is never used on shared, external, nondefault,
  ambiguous or unidentified bridges. Do not attach unrelated services
  to the exclusive cache bridge. Prerouting uses DROP because a TCP reset
  reject is not valid at that hook; a blocked upstream may time out rather
  than fail immediately. A Docker network without a verified IPv6
  endpoint/subnet has no IPv6 bridge rule.
- After the bridge cache starts, a separate local-output guard is also
  installed inside its exact network namespace by host root using
  nsenter with a pinned namespace file descriptor. The live Compose
  container ID, process cgroup, PID, namespace inode and bridge endpoint
  are verified before and after the operation; the host namespace is
  refused and no container NET_ADMIN grant, injected shell or image
  change is needed. The namespace rule rejects TCP 443 to the container's
  own local addresses (including loopback/exact endpoint); the already
  verified host pre-DNAT guard continues to cover public NAT aliases.
  If namespace-local verification fails, the host guard remains in place
  and startup verification reports failure. The local rule is installed
  post-start, not before the first container process runs. A Docker
  autonomous on-failure restart may recreate the namespace; reapply and
  verify the guard after any such restart. Preserve upstream DNS hygiene;
  do not claim zero startup window for arbitrary container-local answers.

Neither mode changes TCP 80, 8088 or 8443, remote/public HTTPS that is not
an explicitly listed NAT alias, other protocols or global firewall policy.
Server replies to incoming subscribers are not selected by destination
port alone: the destination conditions are also required. Counters are
provided without noisy packet logging.

## Configuration and installation

Install nftables on the appliance if absent. Do not replace/flush or
enable a different firewall ruleset as part of this procedure.

The fixed root-owned config is /etc/xcache/sni-guard.json. The installer
creates an empty alias list when absent; it never hardcodes or discovers
public addresses via DNS, HTTP or other services.

    {
      "schema": 1,
      "public_nat_aliases": []
    }

Add only exact public unicast IP addresses that you have independently
verified belong to this appliance's own router/NAT or load balancer.
No domain names, ranges/CIDRs or private/loopback aliases are allowed.
An address shared by unrelated HTTPS origins must not be added casually;
the address is intentionally blocked for cache-to-origin TCP 443.
Keep the file root-owned, nonwritable by group/others, and not a symlink.
The local interface addresses are already handled dynamically without an
alias list. MikroTik/router NAT configuration is unchanged.

Opt in on the dedicated appliance:

    sudo bash appliance/sni-guard/install.sh --install

For a fresh default-bridge installation, prepare the adaptive cache
profile and create the exclusive default Compose network/container
(`docker compose create`, not start) before installing the guard. If the
default network is missing on startup, the guard fails closed; resolve
the network identity first rather than bypass the dependency. Keep the
service-managed cache restart policy no/on-failure, not always or
unless-stopped: automatic Docker startup must not bypass systemd guard
ordering. The installer does not change the Compose networking mode or
restart the running cache.

The managed unit is ordered after Docker/firewall startup and before
cache. Its managed cache-service drop-in requires the guard and runs a
pre-start prepare plus post-start exact endpoint verification. Apply is
serialized and idempotent; if unchanged, it leaves counters intact.
Changed configuration is checked with nft's non-mutating check first,
then replaced in **one atomic batch affecting only the named table**.
Unexpected same-name/unmanaged table structures are refused; readback
verifies the exact chain, matches, destination sets, verdict and scope.
On a failed readback, the previous known guard configuration is restored
when its ownership can be verified; rollback failure is reported rather
than deleting foreign rules. Replacement resets the dedicated counters.

Inspect or reload after an authorized alias/network change:

    sudo /usr/local/sbin/xcache-sni-guard status
    sudo /usr/local/sbin/xcache-sni-guard check
    sudo systemctl reload xcache-sni-guard.service
    sudo /usr/local/sbin/xcache-sni-guard status

A firewall manager that globally flushes rules can remove the table.
Do not globally flush while the cache is live; always verify/reapply
the dedicated guard after an approved firewall reload. Service status
alone is not evidence that the actual kernel table exists.

Remove only during an approved cache-off maintenance window:

    sudo systemctl stop xcache-lancache.service
    sudo bash appliance/sni-guard/install.sh --remove

Removal verifies ownership, deletes only the dedicated table, removes
the managed dependency/unit/helper, retains the alias configuration and
leaves cache stopped. It never removes unrelated tables. Restarting the
cache without the guard is an explicit operator decision.

## Validation

Unit tests exercise alias rejection, exact managed-table ownership,
scope discovery and refusal of shared bridges, idempotence, atomic
replacement and rollback. The dedicated GitHub Actions fixture uses
disposable network namespaces with actual nftables packet handling,
IPv4/IPv6 local/public-alias paths, dynamic local addresses, a simulated
pre-DNAT published port, an unrelated source, pinned namespace-local
loopback/own endpoint rejection and unaffected remote HTTPS, inbound
connections and dashboard port. Public test addresses
exist only inside the isolated topology; no external traffic/certificates
or production firewall rules are used.

References:
- [Netfilter nftables manual](https://www.netfilter.org/projects/nftables/manpage.html)
- [nftables routing information matching](https://wiki.nftables.org/wiki-nftables/index.php/Matching_routing_information)
- [Ubuntu nftables security documentation](https://documentation.ubuntu.com/security/security-features/network/firewall/nftables/)
