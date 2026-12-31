# Allmon3 modernization evidence

Read the [design](../MODERNIZATION-DESIGN.md), [phase 0 inventory](inventory.md) and [phase 1 contracts](contracts.md) together. The inventory describes commit `51db82cc9d6058c5899d42a2a0e46151c9e51dcd`. Later refactors may move source paths. The contracts define the target and do not imply that new endpoints have shipped.

## Phase 0 results

On Debian 13.8 amd64 with Python 3.13, aiohttp 3.11.16 and websockets 15.0.1, `make test` passed all 35 tests with local loopback enabled. The sandbox alone denied the loopback bind. Node syntax checks passed on all five shipped scripts. Nu HTML Checker 26.12.22 reported 14 static HTML errors across the two original pages. A clean Git archive built with `dpkg-buildpackage -b --no-sign` produced allmon3 1.11-1. Package inspection confirmed both HTML pages and the CSS link to `/etc/allmon3/custom.css`. This checks package contents only. No maintainer scripts ran on a target installation.

| Page | Mobile | Desktop |
| --- | --- | --- |
| Dashboard | [360 × 800](screens/dashboard-360x800.png) | [1440 × 900](screens/dashboard-1440x900.png) |
| Voter | [360 × 800](screens/voter-360x800.png) | [1440 × 900](screens/voter-1440x900.png) |

The [browser samples](screens/) and [AMI inputs](fixtures/ami.json) are independent synthetic scenarios. No station data or credentials are required. AMI examples follow the sibling app_rpt `rpt_manager.c` and `chan_voter.c` field order with unrelated lines omitted.

### Parser replay

Feed the decoded response strings to the existing AMI parser in place of the transport. Start with node 1999 and an empty node database. Supply xstat then rptstat to `parse_xstat` and sawstat to `parse_saw_stat`. Feed each voter response separately to `parse_voter_data`. These results were observed against the baseline.

| Scenario | Observed | Regression intent |
| --- | --- | --- |
| Status | 97,262 seconds uptime, keyed 2001 Transceive, 2002 Monitor, PTT and timers as strings | Accept uptime over 24 hours and wire types. |
| Peer address | IP field contains reconnect counts 0 and 1 | Existing parser discrepancy. Do not show these as addresses. |
| Winner | Success, info and danger bars in order | Preserve 255 full scale, mix and inactive flags. |
| Mix only | One info bar with no winner | Keep receiver visible without electing a winner. |
| Master | Primary bar despite Voted Hill | Compare bare names separately from role flags in phase 4. |
| Empty | No bars | Distinguish a valid empty snapshot from a failed transport. |
| Malformed RSSI | ValueError | Require unavailable sample handling in phase 4. |

Host topology, live radio, installed upgrades, rollback and arm64 behavior require separate verification. Use the host matrix in the design. Do not treat a synthetic replay as evidence of a live RF transition.

## Phase 2 results

The [frontend build](frontend-build.md) now emits eight strict TypeScript modules. Both pages use the same HTTP client, menus, login dialogs, commands, stream manager and panel controls. Status rows retain focus during reordering. A legacy stream with no declared interval shows a stale notice at 60 seconds and keeps listening. Local iframe URLs still use the old configuration. Cross-origin frame URLs now produce a warning. The voter still accepts the Python HTML protocol and reconstructs the allowed display elements. Phase 4 replaces that adapter. Phase 5 replaces the current session protocol.

| Check | Result |
| --- | --- |
| TypeScript | Debian 12 compiler 4.8.4 and Debian 13 compiler 4.9.5 passed on the Debian 13 host. |
| Static checks | Asset checksums, module syntax and ESLint recommended rules passed with browser globals and the locally bundled Bootstrap global. |
| Service | All 35 Python tests passed with loopback enabled. |
| Browser | Chromium 156 passed at 360, 768, 1024 and 1440 px at both site roots using synthetic data. Included login, logout, simulated command submission, keyboard navigation, reordered links, interruption recovery and a 90-second gap on one socket. Both pages fit 360 px with Last Recv visible in the dashboard sample. |
| Markup | Nu reported zero errors across both source pages, both packaged pages and 18 captured states. |
| Package | Built a version-substituted temporary copy with `dpkg-buildpackage -b --no-sign -d`. Node and the extracted Debian compiler were outside dpkg, so the build skipped dependency preflight. Verified installed fingerprints, local fonts and licenses, checksums and CSS symlink. Podman user namespaces were unavailable. A full clean container build remains to be verified. |

The visual redesign and use of the bundled Barlow faces belong to phase 3. No host was modified or tested. The [multinode command policy](../MODERNIZATION-DESIGN.md#multinode-command-permissions) remains unchanged.

## Phase 3 · Signal Network

The [dashboard](../web/index.html) and [voter](../web/voter.html) share the AllStarLink header, compact navigation, local Barlow fonts and appearance preference. System follows the browser. An explicit Light or Dark choice syncs between tabs on the same origin. When storage is disabled, manual changes work until reload.

The dashboard keeps each node's heading above its embedded content. It identifies the network source, local receiver activity and connection health. On narrower screens, open **Link details** in a connection row to read fields omitted from the table. Node health changes are announced once per transition. The voter labels each receiver state and shows numeric RSSI alongside the meter. The existing server protocol, command permissions and account system remain in place.

### Review captures

These Chromium captures use synthetic data. Two displayed nodes share a status WebSocket. One has a keyed link and the other has no connections. The voter sample uses the baseline HTML frame. Version text comes from the staged build.

| View | Desktop, 1280 px | Phone, 360 px |
| --- | --- | --- |
| Dashboard | [Light](screens/phase3/dashboard-light-1280.png) · [Dark](screens/phase3/dashboard-dark-1280.png) | [Light](screens/phase3/dashboard-light-360.png) · [Dark](screens/phase3/dashboard-dark-360.png) |
| Voter | [Light](screens/phase3/voter-light-1280.png) · [Dark](screens/phase3/voter-dark-1280.png) | [Light](screens/phase3/voter-light-360.png) · [Dark](screens/phase3/voter-dark-360.png) |

### Customization and checks

The [operator guide](../README.md#dashboard-and-voter-appearance) maps the existing color variables. The package keeps the administrator stylesheet last. The new sample leaves the theme defaults active. Replaying the previous stylesheet verified the old top bar, title, transmit and receiving-row colors in both modes.

Use the [frontend checks](frontend-build.md) to rerun the offline scenarios. Additional staged checks covered widths from 320 to 1280 px, two nodes on one stream and the login and link dialogs. Automated axe-core checks covered representative desktop and mobile views. Live stations, actual radio commands, package upgrades on target hardware and manual screen-reader use were outside this pass.

## Phase 4 — Voter v1

The [operator upgrade notes](../README.md#voter-monitoring-and-upgrades)
and [wire contract](contracts.md#voter-v1) describe the coordinated release.
The phase 2 adapter and phase 3 HTML samples above are historical. Only
the browser draws the current receiver rows and meters.

The Python suite checks AMI parsing, discovery, negotiation and recovery.
The [browser tests](../tests/frontend.cjs) replay [JSON samples](../tests/voter-ws.json)
at both installation paths. A successful empty poll removes all rows.
An incomplete poll, an AMI outage or a disconnected stream keeps the last
readings visible with a warning. Recovery notices keep the socket alive
without changing how often Allmon3 retries AMI.

For the arm64 check, an isolated listener used the existing multinode
configuration and live AMI on an arm64 test host. The CLI and Chromium received a
mixed receiver and an inactive receiver with no winner. Both reported
zero RSSI. The browser used staged assets and a loopback SSH tunnel at
1280 and 360 pixels. No installed files or service configurations changed.

Closing the temporary browser connection marked readings stale and restored live updates after automatic rediscovery. The installed Asterisk and Allmon3 services stayed running.

## Phase 5 — Authentication and command transport

The login dialog supports local credentials and interactive PAM. On
upgrades, configurations without a provider setting use local accounts.
With both providers enabled, existing system identities take precedence.
HTTPS supports optional remembered sign-in with a rotating credential and
a fixed expiry. See the [operator guide](../README.md#sign-in) for revocation,
proxy migration and rollback.

The daemon builds the monitoring allowlist from the same port allocations
it returns in discovery. Apache and nginx forward WebSocket requests to
the master server. The daemon checks the exact path and browser origin
before connecting to a loopback monitor. The command WebSocket uses a
separate internal credential and is absent from the monitoring allowlist.

Loopback verification used real Apache and nginx TLS proxy connections.
The staged daemon with simulated Asterisk verified local HTTPS sign-in,
multinode restrictions, remember across a daemon restart and account
revocation. The automated suites use synthetic PAM conversations.
Native PAM authentication and account checks ran against temporary test
policies. Systemd unit syntax and package contents were checked locally.

## Release verification

The candidate `1.11-1.deb13+lab2` passed clean install and purge, upgrade
from `1.11-1.deb13` and downgrade back to it in disposable Debian 13
systemd guests on native amd64 and arm64 hosts. The designated lab
endpoints rejected the available SSH identity, so verification used the
reachable test hosts.

On both architectures, Apache HTTPS served the packaged UI and the
configured status WebSocket. PAM sign-in used a guest account in
`asl-web-ui`. Remembered sign-in restored after a daemon restart and
rotated its cookie. Revocation survived the downgrade. The node and web
configuration, user hashes and restrictions matched the stable baseline
after rollback. Stable local sign-in worked after the downgrade.

Clean install exposed repeated Apache restarts during module activation.
The package now uses graceful reloads. The rollback procedure temporarily
masks the PAM socket because the old package can restart the daemon before
systemd reloads its service definition.

Chromium verified a live node on the amd64 host with before and after plugin
frames, theme propagation and mobile layout. The command example sent
no command request while signed out. The host had one configured node at
verification time. Multinode plugin inheritance and command scoping were
verified with the automated fixtures.
