# Allmon3 modernization design

**Proposed for review.** Astra owns planning and integration review. After approval, Sol workers implement the agreed phases. Astra Daybreak independently reviews security before release. No deployment or host changes are part of this proposal.

## Operator experience

Keep Allmon3 recognizable as a live radio console. Use the ASL Website Signal Network style guide at its densest operational setting. A compact navigation bar contains the configured logo and title, Home, menu toggle, appearance control and login state. Keep the sidebar available on wide displays and use a keyboard-accessible drawer on narrow screens. Preserve menu order, nesting, single-link targets, external link behavior and the configured Home filter.

Keep bookmarked dashboard selections and `voter.html#NODE1,NODE2`. Preserve selection order, deduplicate IDs and show failures beside the affected node. Start each panel with its number, override or description, connection health and available commands. Follow with the before slot, transmit and receive indicators, connected links and the after slot. Keep existing status fields, timers, keyed source, link modes, sorting and target selection. Show a clear stale state during outages. Never imply silence from missing data.

Use a 4 px spacing grid, 14–16 px table text, Inter with system fallbacks, plus a system monospace stack for fixed-width text. Set node panel names, the header title and dialog titles to 1 rem at weight 600. Keep node and activity visible on phones, allow secondary fields to wrap or expand and contain any horizontal scroll inside the table. Keep focus and scroll stable during updates. Use labeled controls, visible focus, keyboard dismissal and focus return for dialogs. Announce changes in connection health without reading every poll. Respect reduced motion.

| Role | Light | Dark |
| --- | --- | --- |
| Page and panel | #F3F4EE and #FFFFFF | #081721 and #10212B |
| Primary text | #10212B | #F3F4EE |
| Links and focus | #087482 | #78DFEB |
| Activity, caution and alert accents | #B7EF4A, #F2B544, #D9594C | Same accents |

Pair each accent with a label or symbol. Test actual foreground and background pairs for WCAG AA. Use CSS variables shared by both pages. Apply `data-bs-theme` before first paint using a local script. Default to System. Store only the appearance choice under `allmon3.theme` in local storage. Light and Dark override the OS. System follows live media query changes. Synchronize tabs and fall back safely when storage fails.

Load `css/custom.css` last on both pages. Retain existing user files across package upgrades, publish a selector and variable migration table and test a representative override. Preserve `web.ini` title, logo, menu settings, node overrides, voter titles and global and per-node system commands. Preserve voter filtering and `@` source and `%` target substitutions. Render labels, telemetry, errors and command output as text. Keep command previews and confirmations bound to the selected node even if the table changes.

## Frontend and delivery

Use strict TypeScript compiled to native browser ES modules. Separate API transport, session state, theme, menus, stream lifecycle, status rendering, voter rendering, plugin management and command dialogs. Validate incoming data at runtime. Use DOM APIs and keyed row updates. Remove inline handlers and globals. Preserve the current status wire format. Resolve HTTP, WebSocket, asset and plugin paths from one application directory URL, including installs at `/` and `/allmon3/`. Normalize directory redirects and use WSS under HTTPS.

Target Bootstrap 5.3.9 CSS and bundle. Confirm the latest stable 5.3 release at dependency freeze and record any revision. Vendor Inter WOFF2, icons and Bootstrap with licenses, source provenance and checksums. Ship all UI dependencies locally. No browser CDN requests, runtime package manager or network fetch during Debian builds. Existing operator links and backend data sources remain available.

Declare compiler and validation dependencies for supported Debian suites. Compile from source in a clean offline build, fail on type errors and clean generated outputs. Extend `web/Makefile` beyond its current top-level globs to install fonts, nested modules, SDK, images and license files. Preserve version substitution, invalidate stale modules on upgrade and check package contents under DESTDIR. Exercise Debian and container entry points against the same artifacts. Keep this review document outside the installed documentation.

## Per-node plugins

Add paired options to an existing node section in `allmon3.ini`. This fragment omits unchanged AMI settings.

```ini
[1999]
plugin.weather.url = plugins/weather/index.html?units=metric
plugin.weather.location = before
plugin.telemetry.url = plugins/telemetry/index.html
plugin.telemetry.location = both
plugin.notes.url = plugins/notes/index.html
plugin.notes.location = after
```

Names are case-insensitive ASCII letters, digits, hyphens or underscores, normalized to lowercase. Require one URL and one location per name. Accept only `before`, `after` and `both`. Order each slot by the first appearance of each name in the section. Treat duplicate options, incomplete pairs and invalid locations as configuration errors with section and key diagnostics. Validate before activation and retain the last good configuration on failed reload. Never log URL parameters.

Resolve `plugins/weather/` beneath the application directory and `/weather/` from the same server root. Read URL options without INI interpolation so percent escapes survive. Reject schemes, authority, protocol-relative paths, backslashes, traversal including encoded separators or dot segments, fragments and reserved query keys. Verify normalized origin and path on the server and again in the browser. Preserve unrelated query parameters. Serve plugins from administrator-controlled files. Enforce same-origin framing and prevent external redirects. Same-origin scripts have application privileges, including the ability to act as a signed-in operator. Do not install untrusted content or expose writable uploads there.

Extend `GET master/node/{node}/config` with an ordered `plugins` array. Each entry contains `name`, `url` and `location` strings. Keep `statport` and `cmdport`. Drop the two legacy iframe fields when plugins ship. Expose no AMI credentials. Resolve each displayed member of `multinodes` to its owning configuration. By default inherit the owner's definitions. An explicit member section with `colocated_on` pointing to that owner may specify its own complete plugin list or `plugins = off` to suppress inheritance. Reject a conflicting owner or a list combined with `off`. Read member settings before resolving the transport, since the current loader skips colocated sections. Always use the owner's command port, use the actual displayed member for the node argument and check permissions on that member. Reject ambiguous ownership. Keep a shared status connection for members using the same stream.

For every enabled slot create a separate titled iframe. Use GET with precisely these injected query parameters, each occurring once.

| Parameter | Meaning |
| --- | --- |
| `node` | Displayed decimal node ID |
| `cmdport` | Owning configuration's decimal command port, informational only |
| `embedloc` | Actual slot, either `before` or `after` |

For example, the first slot could request `/allmon3/plugins/weather/index.html?units=metric&node=1999&cmdport=16701&embedloc=before`. A `both` entry issues two independent requests. No tokens or passwords in URLs. Key instances by node, name and slot. Mount once, observe document size with bounded height and scroll fallback, propagate resolved theme, and disconnect observers and listeners on navigation or removal. Isolate load failures to the slot and offer retry. Never reload on a status update.

Phase 6 removes `iframepre` and `iframepost` without a compatibility release. Warn about obsolete keys and document conversion to named plugins. Do not load legacy URLs.

Offer a local optional module `js/plugin-sdk.js` with `getContext()`, `getTheme()`, `onThemeChange(callback)` returning an unsubscribe function, `resize()`, `getLoginStatus()` returning a boolean asynchronously, and asynchronous `sendCommand(cmd)`. Resolve the installation base from the SDK module URL. Read context from the iframe query, validate it and submit the contextual node and command through the same authenticated HTTP client as the dashboard. Return structured success or error and never retry commands automatically. Treat all client input as untrusted. The SDK confers no authority.

## Voter stream

Keep `GET master/node/{node}/voter`, titles, allocated voter ports and configured polling cadence. Replace HTML construction in `AMIParser.parse_voter_data` and HTML error frames with full JSON snapshots. Advertise `voterSchema: 1` in discovery and negotiate `allmon3.voter.v1` on the socket. Upgrade frontend and backend together. Reject incompatible clients with a reload notice and document the wire change for external consumers.

```json
{
  "version": 1,
  "node": 1999,
  "state": "ok",
  "clients": [
    {"id": "Hill", "label": "Hill", "rssi": 255, "voted": true, "mix": false, "inactive": false},
    {"id": "Local Mix", "label": "Local", "rssi": 82, "voted": false, "mix": true, "inactive": false}
  ]
}
```

Preserve AMI order and match the voted receiver against the original client identity before stripping Mix and Inactive markers for display. Keep flags independent. A lone mix client with no voted receiver is valid. Show raw integer RSSI from 0 through 255. Preserve bar width of 100% at 255 and otherwise `10 + 0.35 × RSSI` percent. Supply accessible meter values on the raw scale. Show missing or malformed samples as unavailable with null RSSI. Never reuse another client's reading.

Use `empty`, `reconnecting` and `error` with empty client arrays for no receivers, AMI recovery and failure respectively. Separate transport loss from AMI failure. Validate schema and node before replacing the view. Mark previous values stale on invalid data. Unknown versions require refresh or upgrade. Clear retired rows on the next valid snapshot.

Maintain one subscription per required stream, bounded latest snapshots per node, prompt deregistration on disconnect and AMI idle keepalives. Reconnect with capped exponential backoff and jitter. Cancel timers, stale fetches and sockets on removal or page exit. Restore on page return and ignore callbacks from prior generations. Test stalled readers and repeated selection changes for bounded memory.

## Identity and command authorization

New installations use these `web.ini` defaults. Preserve local-only authentication on existing installations until the administrator opts in.

```ini
[web]
AUTH_PROVIDER = both
ALLOW_LOCAL_HTTP = yes
SESSION_IDLE_MINUTES = 30
SESSION_MAX_HOURS = 8
REMEMBER_LOGIN = yes
REMEMBER_DAYS = 30
```

* `local` retains the configured users file and `allmon3-passwd`. Missing provider on upgrade selects local.
* `pam` permits only eligible system accounts. Follow ASL WebUI's dedicated privileged helper pattern with a separate Allmon3 PAM service, protected Unix socket, verified caller identity, bounded requests and timeouts. Keep the web daemon unprivileged. Require PAM authentication and account management, deny UID zero and require primary or supplementary membership in `asl-web-ui`. Never auto-enroll users. Fail closed on missing helper, group or account.
* In `both` mode the server resolves the username before checking a password. An existing system identity takes precedence and must pass PAM and group checks. Only a confirmed absent system identity can use the local database. Never fall back after a failed check or lookup error. Do not offer a provider selector. Flag duplicate usernames during migration, especially on HTTP-only installations.

Keep the existing restrictions file format `USER | NODE,NODE`. Listed users may command only listed nodes. Unlisted users retain unrestricted node access, so operators must review group membership and restrictions before enabling PAM. Validate the complete file before activation. Reject malformed restrictions without broadening access. Check current account eligibility, provider, restrictions and node ownership on every command, including SDK requests. Preserve the existing multinode behavior described below.

Bind internal command WebSockets to loopback and authenticate the backend connection. Replace proxy routing to arbitrary numeric ports with an allowlist derived from status and voter allocations. Reject command ports, unknown ports and nonmatching paths. Keep configuration and proxy changes synchronized on reload. Enforce browser Origin checks on public sockets. Preserve anonymous monitoring where currently enabled.

Require HTTPS for PAM and remembered sessions. With `ALLOW_LOCAL_HTTP = yes` (default), permit local password login and commands over HTTP. With it disabled, HTTP remains available for anonymous monitoring only. Plain HTTP exposes credentials and session traffic to interception. Warn before entry. Document TLS termination, trusted proxy addresses and canonical public origin. Strip spoofed forwarding headers and use the verified client address for PAM and throttling. Rate-limit by source and account with generic failure responses. Log provider, principal, node, action category and outcome without secrets or command payloads.

Support interactive PAM challenges, including a password followed by a one-time code. Return HTTP 202 with a short-lived opaque challenge ID, prompt text and echo flag. Submit the ID and answer to `POST master/auth/continue` with the same CSRF context. Bind challenges to one browser session and provider, expire after two minutes, limit to five prompts and release helper resources on timeout, cancellation or completion. Issue credentials only after the final account and group checks.

### HTTP contract

All paths are application-relative. Use same-origin requests, no-store session responses and host-only HttpOnly, SameSite=Lax cookies scoped to the installation. Set Secure on HTTPS cookies. Use separate, nonpersistent HTTP cookies only for local compatibility sessions and their CSRF context. Never accept a session across schemes. Check exact Origin and a session-bound `X-CSRF-Token` for every mutation including login and restoration. Issue an anonymous CSRF context before login and rotate it on identity changes.

| Request | Proposed behavior |
| --- | --- |
| GET `master/auth/check` | Report authenticated state, available providers, principal if present, CSRF token and whether restoration is available. Polling never extends idle time. |
| POST `master/login` | Form fields `user`, `pass`, `remember`. Resolve provider on the server. Accept omitted provider in single-provider mode. Replace the session on success. |
| POST `master/auth/restore` | Redeem and rotate a remembered credential and issue a fresh session after eligibility checks. |
| POST `master/cmd` | Preserve form fields `node`, `cmd` and existing `SUCCESS` or `ERROR` response keys. Validate before dispatch. |
| POST `master/auth/logout` | Revoke this device and session and expire both cookies. Retire mutating GET logout with HTTP 405. |
| POST `master/auth/revoke-all` | Revoke all sessions and remembered credentials for the authenticated principal. |

Return 400 for invalid input, 401 for expired or invalid credentials, 403 for denied requests, 429 for throttling and 503 for unavailable dependencies. After session loss, restore or prompt for login and require explicit command resubmission. Never replay pending commands.

### Remember me for [issue #277](https://github.com/AllStarLink/Allmon3/issues/277)

Default to an eight-hour absolute lifetime and 30-minute idle limit for in-memory sessions, replacing the current one-hour idle policy. Only intentional authenticated activity resets idle time. The unchecked “Remember me for 30 days” box appears only when enabled. Without consent use a session cookie only and clear any prior remembered credential on this device. With consent issue an independent opaque random selector and 256-bit random validator. Store only the validator digest with selector, family ID, provider, principal, issue time, fixed UTC expiry, rotation and revocation state in service-private SQLite under `/var/lib/allmon3/`. Protect directory and journal files. Never persist passwords, PAM conversations or raw validators.

On browser or service restart, idle expiry or absolute session expiry, explicitly restore once via POST. Recheck account eligibility and restrictions, compare the digest in constant time and consume and replace the validator atomically. Rotation never extends the original 30 days. Coordinate simultaneous tab restores and retain consumed digests until expiry to detect replay. A confirmed replay revokes the family and derived sessions. A losing concurrent request must never overwrite a newer cookie. Test the race and document any required fresh sign-in.

Provide administrative revocation by provider and username. Revoke on logout, provider disablement, local password change or account removal. Recheck PAM account validity and group membership on restore and protected use. Document explicit revocation for external password changes without a reliable notification hook. Reject expired or revoked families, purge expired records and fail closed for remembered access on database errors. Keep fresh login without persistence available. Version migrations transactionally and invalidate legacy sessions on upgrade. Rollback requires revoking remembered credentials and restoring matching frontend, service and proxy configuration.

## Implementation order

After design approval, establish regression fixtures and freeze the API examples. Sol workers then deliver the offline frontend build and shared shell, the dashboard and themes, the voter protocol with its renderer, the authentication and proxy changes, and finally plugin integration. Ship a minimal read-only example and a command example requiring an explicit operator action. Astra reviews each change against the criteria below. Keep the old voter client and server paired until coordinated cutover.

## Review and acceptance

1. **Baseline.** Capture existing menus, overrides, command forms, supported Debian suites, proxy paths and anonymized AMI fixtures. Record mobile and desktop views and upgrade behavior. Agree on breaking changes before implementation.
2. **Build and UI.** Establish offline strict compilation, local assets, shell, theme, dashboard and command parity. Run HTML validation on both entry points and rendered fixtures, JavaScript syntax and lint checks on emitted modules, strict type checks and browser tests at 360, 768, 1024 and 1440 px. Verify keyboard flow, zoom, theme changes, no external dependency traffic, no console errors and custom CSS after upgrade.
3. **Backend and security.** Exercise all providers, duplicate usernames, restricted and unrestricted accounts, malformed reloads, proxy allowlisting, CSRF, idle expiry, restart, clock-controlled 30-day expiry, rotation races, revocation and unavailable dependencies. Verify denied commands never reach AMI.
4. **Plugins and voter.** Test both base paths, multiple ordered plugins, both slots, query encoding, bad URLs, obsolete key warnings, multi-node ownership, SDK denial and teardown. Replay voted, inactive, mix-only, malformed and disconnected streams. Verify bounded memory and recovery under repeated reconnects.
5. **Release gate.** Run existing Python tests, clean offline Debian builds, install, upgrade and rollback on amd64 and arm64. Astra Daybreak independently reviews identity, session storage, proxy exposure, command scope, DOM injection and plugin trust. Resolve findings and repeat affected tests. Publish operator migration steps and wire contracts before rollout.

### Future verification inventory

Use these hosts only in a separately authorized verification phase. Record observed versions and topology before assigning tests. Use read-only checks by default and arrange controlled command tests separately.

| Test environment | Coverage |
| --- | --- |
| Baseline lab host | Baseline and local authentication |
| Authentication lab host | PAM and mixed-provider behavior |
| arm64 lab host | arm64 packaging and browser smoke tests |
| Multinode test host | Multiple nodes, per-node plugins and command routing |
| arm64 voter test host | Single mix-type voter and reconnect behavior |

### Multinode command permissions

Decision 5 is closed. Keep the existing [selected-node authorization](src/asl_allmon/allmon3_server/__init__.py) and [command listener checks](src/asl_allmon/allmon3_ws_cmd/__init__.py). Administrators configure permissions with knowledge of which nodes share an Asterisk instance. Preserve existing command templates and CLI access. Do not introduce a separate restricted command list or additional checks on node numbers inside command text.
