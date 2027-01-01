# Phase 0 · Allmon3 compatibility inventory

Source snapshot `51db82c`. This records shipped behavior and test targets. No host inspection, package installation or live commands are implied. The [design](../MODERNIZATION-DESIGN.md) describes proposed changes.

## Navigation and customization

* [Dashboard](https://github.com/AllStarLink/Allmon3/blob/51db82cc9d6058c5899d42a2a0e46151c9e51dcd/web/js/index.js) defaults to GET `master/node/listall`. [Voter](https://github.com/AllStarLink/Allmon3/blob/51db82cc9d6058c5899d42a2a0e46151c9e51dcd/web/js/voter.js) requires a fragment and alerts when absent. Both parse comma-separated IDs with `parseInt`, reserve panels in URL order and reload on hash changes. Duplicates and malformed IDs lack validation.
* [Startup](../src/allmon3) reads `/etc/allmon3/menu.ini` or `--menuconfig`. Without entries, [createSidebarMenu](https://github.com/AllStarLink/Allmon3/blob/51db82cc9d6058c5899d42a2a0e46151c9e51dcd/web/js/functions.js) makes one `index.html#ID` link per listed node. Custom sections replace the list without changing polling. Section and option order and label case survive. Contrary to the [sample](../conf/menu.ini.example), there is no alphabetical sort and the renderer processes every single-link entry.
* Put `type` first. A `menu` section becomes one labeled dropdown. Numeric values point to `index.html#ID`. A `single` section uses the entry label and numeric values become `#ID` on the current page. Other values can include fragments such as `#1999,1998`, relative paths or external URLs. Singles and nonnumeric dropdown links honor trailing target suffixes such as `_blank` before `CONFIG_MENU_SINGLE_TARGET` (default empty). The suffix regex uses a character class and can strip unrelated endings. Some same-page links explicitly reload.
* [web.ini](../conf/web.ini) and its [loader](../src/asl_allmon/web_configs/__init__.py) supply both pages through GET `master/ui/custom/html`. `CONFIG_HEADER_TITLE` sets banner and document title, `CONFIG_HEADER_LOGO` selects an image under `img/` (shipped empty string leaves the ASL logo), and `HOME_BUTTON_URL` accepts a filtered bookmark. Shipped Home is `index.html`, missing-key fallback is `/allmon3/`. Other GET suffixes under `master/ui/custom/` are `menu`, `overrides`, `commands` and `nodecommands/ID`. Keep required sections `[syscmds]`, `[node-overrides]` and `[voter-titles]` even when empty. Overrides replace dashboard panel descriptions. Voter titles default to `Voter ID`.
* [index.html](https://github.com/AllStarLink/Allmon3/blob/51db82cc9d6058c5899d42a2a0e46151c9e51dcd/web/index.html) and [voter.html](https://github.com/AllStarLink/Allmon3/blob/51db82cc9d6058c5899d42a2a0e46151c9e51dcd/web/voter.html) load local Bootstrap, [main.css](../web/css/main.css), then [custom.css](../conf/custom.css). Record overrides of `--am3-navbar-*`, `--am3-nodetitle-*`, `--am3-conntable-*`, `--am3-node-*`, `.nodeline-header`, `.node-conn-keyed`, `.node-conn-noconn` and `.am3-tx-*` for migration. Sidebar collapses below Bootstrap md.
* Dashboard discovery supplies nullable `iframepre` and `iframepost`. Each URL loads unchanged before or after status, with no context parameters. Height is read from the embedded document once on load, which assumes same-origin access.

## Operator controls

[Command dialogs](https://github.com/AllStarLink/Allmon3/blob/51db82cc9d6058c5899d42a2a0e46151c9e51dcd/web/js/commands.js) check login on opening. Dashboard headers offer map and stats links in new tabs, linking and system commands. Voter headers offer system commands. Clicking a connected row sets a page-global target. Signed-in row unlink opens Disconnect with that target and still requires Execute.

| Link action | Normal | Permanent |
| --- | --- | --- |
| Connect | 3 | 13 |
| Disconnect | 1 | 11 |
| Monitor | 2 | 12 |
| Local Monitor | 8 | 18 |
| Disconnect All | 6 | 6 |

Link output is `rpt cmd SOURCE ilink CODE TARGET`. Permanent defaults to No. Target is required except for Disconnect All, where empty becomes 0 and populated input survives. The form checks presence only.

System commands list global templates then optional `[syscmds-ID]`, in configuration order. INI keys become lowercase commands and values are labels. Voter includes only commands beginning with `voter`, dashboard excludes those. The client removes up to two single quotes and replaces the first `@` with source and first `%` with target (fallback `NODE`). Template text remains editable. Custom clears it. Selection and text are required. Execute hides the action and footer Close during the request, then displays output and restores controls.

Login uses form submission including Enter. Command execution uses explicit buttons. Native controls and Bootstrap handle keyboard navigation and modal dismissal. There are no application hotkeys. Row selection uses click on a nonfocusable row, and table updates replace its DOM. Test Tab, Shift+Tab, Enter, Space, Escape and focus return, including keyboard-only target selection during updates. Keep source and target stable across panels and never replay a command after login.

## Discovery, streams and sessions

[Node loading](../src/asl_allmon/node_configs/__init__.py) skips sections with `colocated_on`. An owner adds its other `multinodes` members to the list and maps them to itself. Startup allocates consecutive ports from `WS_PORT_START` (16700), per owner in status, command, then configured `voters` order. Default `pollinterval` and `vpollinterval` are one second, `retryinterval` is 15 seconds.

[HTTP handlers](../src/asl_allmon/allmon3_server/__init__.py) return JSON envelopes, normally `SUCCESS` for discovery. GET `master/node/ID/config` returns owner `statport`, `cmdport` and frame URLs. GET `master/node/ID/voter` uses the owner's port map keyed by displayed ID and returns `voterport` and `votertitle`. Missing discovery data can return HTTP 400. Monitoring and UI discovery require no login.

* [Status](../src/asl_allmon/allmon3_ws_status/__init__.py) sends JSON keyed by node ID. Recovery marks affected IDs with the string `ERROR` and adds an `ERROR` message. Display `DESC`, positive `UPTIME`, connection count and source from `RXKEYED`, `TXKEYED`, `TXEKEYED`, `CONNKEYED` and `CONNKEYEDNODE`. Local and network activity drive elapsed timers and the shared TX favicon. Telemetry/playback, remote playback and idle have separate labels.
* Sort `CONNS` by ascending `SSK`, putting −1 last with numeric IDs before nonnumeric ones in that group. Last Recv uses `SSU`, Never for unknown and zero for keyed. CONNECTING styling wins over keyed. Node, description and Last Recv remain visible, md adds `CTIME` and `MODE`, lg adds `DIR` and `CSTATE`.
* [Voter parser](../src/asl_allmon/ami_parser/__init__.py) emits HTML with receiver order, raw RSSI, bars and Last Update. Width is 100% at 255, otherwise 10 + 0.35 × RSSI percent. Voted matching precedes label cleanup. Mix overrides voted color and Inactive overrides both. Missing readings initialize to zero. The browser inserts frames as HTML. JSON migration needs coordinated client and server upgrades.
* The [broadcaster](../src/asl_allmon/ws_broadcaster/__init__.py) coalesces pending samples by key per subscriber. Dashboard currently opens a socket per selection even for shared ports. Test slow readers, disconnect cleanup, idle recovery and shared streams. Browser socket errors lack automatic reconnect.
* [Local security](../src/asl_allmon/security/__init__.py) verifies Argon2 hashes and rejects literal username `user`. POST `master/login` takes URL-encoded `user` and `pass`, replaces the previous session and returns `SUCCESS` or `SECURITY`. SimpleCookieStorage carries `auth_sess`, a UUID referencing in-memory state. GET `master/auth/check` returns Logged In or No Session. Both 15-minute browser checks and commands refresh the one-hour idle timeout. GET `master/auth/logout`, security reload and restart invalidate sessions at their respective scopes.
* POST `master/cmd` takes `node` and `cmd` (1–256 characters). Listed users are checked against the submitted member before owner lookup. Unlisted users are unrestricted. The check does not establish the scope of editable CLI text. Dispatch uses the owner's localhost command socket with a 30-second overall deadline. The UI attempts Base64 decoding on `SUCCESS` and handles `ERROR` and `SECURITY`. Preserve configurable users and restrictions paths and [allmon3-passwd](../src/allmon3-passwd).

## Proxy and package boundaries

[Apache](../conf/allmon3.conf) and [nginx](../conf/nginx.conf) map `/allmon3/` to `/usr/share/allmon3/` and strip `/allmon3/master/` before forwarding to localhost port 16080. Both route numeric `ws/PORT` to local ports without a stream allowlist. Apache matches a numeric prefix on Upgrade, nginx anchors the path. `WS_BIND_ADDR` defaults to all addresses. Browser sockets follow HTTP/HTTPS as WS/WSS. Voter replacement produces `/allmon3//ws/PORT`. Test normalized URLs at both root and subdirectory installations without relying on proxy slash merging.

[Publishing](../.github/workflows/make_and_publish_pkgs.yml) offers Debian 12 Bookworm and 13 Trixie on amd64. [Local builder](../builder/dockerbuild.sh) defaults to Bookworm. [Control](../debian/control) declares Architecture all, debhelper compat 13 and pandoc. This does not establish arm64 runtime coverage. [Docker](../docker/Dockerfile) lists both slim bases and defaults to 13, but [initialization](../docker/allmon3-init.sh) fetches Debian 13 repository setup and installs published packages.

[Makefile](../Makefile) separates `verset` placeholder replacement from install. [Web install](../web/Makefile) copies two HTML files, top-level CSS, JS, PNG and favicons. [Configuration install](../conf/Makefile) stages files under `/etc/allmon3`, examples in documentation and Apache configuration separately. [Debian links](../debian/allmon3.links) exposes the administrator's CSS through the web root.

[prerm](../debian/prerm) skips unconfiguration on upgrade. [postinst](../debian/postinst) creates the service account if missing, sets owner and mode 0660 on node configuration and user files, enables Apache modules and configuration when available, rewrites legacy list templates and Reason Here quoting in web.ini, rotates recognized default passwords and requests a service restart.

For each suite, compare clean install, modified upgrade and rollback on amd64 and arm64. Check conffile decisions, intentional rewrites, credentials, permissions, CSS symlink and computed override, menu and Home bookmarks, versioned assets and service recovery. Verify offline builds and staged assets independently of the published container. These checks remain release gates.
