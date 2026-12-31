# Proposed Allmon3 v1 contracts

This is a planning specification for Sol. “Must” defines acceptance after approval. The [design](../MODERNIZATION-DESIGN.md) governs scope. Examples use synthetic data. Additional fields, timing choices and error codes below are proposed defaults. Use these examples as the phase 1 reference. Phase 2 keeps legacy session and voter wire formats until the coordinated replacements in phases 5 and 4 respectively.

## Browser and transport

Derive one application directory from the final page URL after redirecting a directory without its trailing slash. Resolve paths below relative to that directory, preserving origin including port. Test both `/` and `/allmon3/`. Use same-origin credentials and forbid API redirects. Map HTTP to WS and HTTPS to WSS for `ws/{port}`. Allow only exact configured status and voter paths and the canonical browser Origin. Never dial `cmdport` from the browser.

Use UTF-8 JSON objects with exactly one of `SUCCESS` and `ERROR` for HTTP replies. Emit `application/json`, accept legacy `text/json` for unchanged reads. Validate required fields and types before use, ignore additive fields within a supported version. Treat malformed replies, missing data and unexpected redirects as failures. Render all remote strings as text, including decoded output. Use maps for user-defined keys. Allow only HTTP(S) navigation after URL resolution. Retain configured external links and targets with opener isolation.

Node IDs are positive safe integers on JSON number fields and decimal strings in paths, keys and forms. Validate entire hash tokens, normalize leading zeros, deduplicate in first-seen order and reserve panels before asynchronous work. Show invalid selections individually. No dashboard hash uses listall. No voter hash shows selection guidance and opens no socket. Home follows configured URL.

### Read endpoints

All rows are GET requests relative to `master/`. The last column describes the value of `SUCCESS` per the [manager](../src/asl_allmon/allmon3_server/__init__.py) and [menu loader](../src/allmon3), with proposed discovery extensions below.

| Path | Value |
| --- | --- |
| `node/listall` | Ordered integer array, e.g. `[1999,2000]` |
| `node/{node}/config` | Status and plugin discovery |
| `node/{node}/voter` | Voter discovery for the requested voter |
| `ui/custom/html` | String fields `HEADER_TITLE`, `HEADER_LOGO`, `HOME_BUTTON_URL`, `CONFIG_MENU_SINGLE_TARGET` |
| `ui/custom/menu` | Ordered section array, e.g. `[{"Radio":[{"type":"menu"},{"Hill":"1999"}]}]`. Empty `{}` uses listall. Preserve nesting and order. Preserve all entries in a section of type `single` |
| `ui/custom/overrides` | Node string to description string |
| `ui/custom/commands`, `ui/custom/nodecommands/{node}` | Ordered template to label objects, empty `{}` allowed. Append node entries after global entries |

```json
{"SUCCESS":{"statport":16700,"cmdport":16701,"plugins":[{"name":"weather","url":"plugins/weather/?units=metric","location":"both"}],"pollSeconds":1}}
```

```json
{"SUCCESS":{"voterport":16702,"votertitle":"Hill","voterSchema":1,"pollSeconds":0.5}}
```

Ports are integers 1–65535. Proposed `pollSeconds` is the positive configured interval for this stream, including fractional seconds. During dashboard transition accept missing plugins as an empty list and absent interval with a provisional 60-second stale deadline. Missing voterSchema is incompatible. Preserve default title `Voter {node}`. Return 404 for unknown discovery IDs.

### Status and lifecycle

Keep the [status producer](../src/asl_allmon/allmon3_ws_status/__init__.py) and [parser](../src/asl_allmon/ami_parser/__init__.py) wire types. Each text message replaces only included selected members belonging to that socket. Never clear another member on a partial update.

```json
{"1999":{"DESC":"Hill","UPTIME":300,"TXKEYED":true,"TXEKEYED":false,"RXKEYED":false,"CONNKEYED":true,"CONNKEYEDNODE":"2001","CONNS":{"2001":{"DESC":"Valley","IP":null,"DIR":"IN","CTIME":"00:01:30","CSTATE":"ESTABLISHED","MODE":"Transceive","PTT":"1","SSK":"0","SSU":"4"}}}}
```

```json
{"1999":"ERROR","2000":"ERROR","ERROR":"Reconnecting"}
```

The legacy IP field can carry reconnect counts because XStat parsing skips the peer address. Preserve wire behavior pending separate correction. Keep false keyed-node sentinel, optional IP, false PTT and -1 timing defaults, numeric strings from SawStat and unknown modes. Preserve keyed source, uptime, transmit timers, numeric SSK ordering, selection and overrides per [dashboard](../frontend/index.ts). Reconcile by member and link identity without moving focus or scroll. Freeze timers and visibly mark stale on invalid samples, AMI errors, loss or no valid frame for `max(5, 3 × pollSeconds)` seconds per member. Never infer idle. Distinguish AMI recovery from socket failure.

Reference-count one socket per resolved stream and protocol. Coalesce pending snapshots by member, keep one latest per key and bound each reader's queue. Deregister disconnected or stalled readers promptly and preserve idle AMI keepalives. On transient loss rediscover and retry with random delay between half and all of `min(30, 2^attempt)` seconds starting at attempt zero. Reset after valid data. Stop on explicit incompatibility or permanent discovery failure. On hash changes diff selections, cancel retired fetches, timers and subscriptions and ignore late callbacks by generation. Dispose on pagehide, rebuild once on pageshow including cache return.

## Plugin discovery and SDK

Parse raw [node options](../src/asl_allmon/node_configs/__init__.py) before skipping colocated sections. Pair `plugin.NAME.url` and `plugin.NAME.location` by lowercased ASCII `[A-Za-z0-9_-]+`. Require exactly one each, location `before`, `after` or `both`. Order by first option occurrence. Reject duplicates, incomplete pairs, conflicting owners and simultaneous list and `plugins = off`. Report section and key only. Activate a fully validated configuration and matching proxy allocations together or retain the last good generation.

For owner 1999 listing member 2000 in multinodes, 2000 inherits the owner's list. A 2000 section declaring `colocated_on = 1999` may replace the entire list or suppress it with off. Discovery returns effective definitions and owner ports. Authorize and dispatch as 2000. Never expose AMI secrets.

Validate raw and decoded URL components before normalization on both sides. Require a nonempty local path, either application-relative or single-slash root-relative. Reject schemes, authorities, fragments, controls, backslashes, malformed escapes, encoded path separators, dot segments and ambiguous repeated encoding. Check resolved origin and path containment for the selected base. Reject decoded query names matching node, cmdport or embedloc case-insensitively. Preserve other query pairs including duplicates. Append each reserved key once in the following order.

```text
/allmon3/plugins/weather/?units=metric&node=2000&cmdport=16701&embedloc=before
/allmon3/plugins/weather/?units=metric&node=2000&cmdport=16701&embedloc=after
```

Use separate titled GET frames keyed by displayed node, normalized name and slot. Mount once per unchanged definition. Remove legacy iframe keys and response fields at plugin cutover. Warn on obsolete settings without loading them. Enforce self-only framing and prohibit external redirects at serving time. Only administrator-controlled files are eligible. Same-origin scripts can exercise operator privileges.

Pass resolved light/dark to the frame root via `data-bs-theme` on load and changes. Observe document size, cap at one viewport height with internal scrolling, disconnect observers and listeners on removal or navigation. Provide per-slot retry for failed loads, including a manual reload control when browser load events cannot establish success. Status updates never remount frames.

Optional ES module `js/plugin-sdk.js` derives the installation directory from its module URL. No global variables.

| Export | Contract |
| --- | --- |
| `getContext()` | Immutable `{node:2000,cmdport:16701,embedloc:"before"}`. Throw TypeError for missing, duplicate or invalid context |
| `getTheme()`, `onThemeChange(fn)` | Resolved light or dark string. Callback receives changes. Return an idempotent unsubscribe function from registration |
| `resize()` | Request bounded remeasurement, no return value |
| `getLoginStatus()` | Promise of boolean from check, false on failure, no restoration |
| `sendCommand(cmd)` | Explicit action only. Use contextual node and shared HTTP client. Resolve `{ok:true,output:"OK"}` or `{ok:false,status:403,code:"denied",message:"Denied"}`. Use status 0 for local or transport failure. Never replay |

## Voter v1

Require discovery schema 1 and negotiate exactly `allmon3.voter.v1`. Reject missing or incompatible offers before subscription. Show reload/upgrade guidance for explicit mismatch, including missing selected protocol. Browser handshake errors can be opaque, so rediscover on failure and show compatibility guidance alongside persistent connection errors. Update [voter browser](../frontend/voter.ts), server and [CLI](../src/allmon3-voter-client) together. No HTML fallback.

```json
{"version":1,"node":1999,"state":"ok","clients":[{"id":"Hill Inactive","label":"Hill","rssi":null,"voted":true,"mix":false,"inactive":true},{"id":"Local Mix","label":"Local","rssi":82,"voted":false,"mix":true,"inactive":false}]}
```

Each text frame is a full snapshot. Keep the full trimmed Client value as id. First match Voted exactly against that id. For bare Voted names from chan_voter, fall back to a unique match after stripping the trailing metadata sequence Mix/mix, Master, ActiveMaster, Inactive (each optional). Multiple fallback matches yield an error snapshot. Unmatched or absent Voted means no winner. Derive label separately by removing only Mix/mix and Inactive metadata, retaining master markers. In the example bare Hill selects Hill Inactive. Preserve order and independent booleans. Allow no winner. Associate RSSI only with its own client block. Missing, repeated, malformed or out-of-range readings become null. Use unique nonempty IDs, treat ambiguous duplicate identities as an error snapshot. An ok frame has at least one client. Other states require empty arrays.

| State | Meaning and view |
| --- | --- |
| `empty` | Successful poll with no receivers, remove rows |
| `reconnecting` | AMI recovering, mark previous readings stale |
| `error` | Poll or parse failure, show failure and stale readings |

Validate entire snapshot and requested node before rendering. Invalid frames retain stale values. Unknown version stops retries pending upgrade. Reconcile all retired rows on next ok or empty. Display integer RSSI on a 0–255 accessible meter. Null displays unavailable without a numeric meter. Widths for 0, 82, 254 and 255 are 10%, 38.7%, 98.9% and 100% respectively.

## Identity and commands

Require HTTPS for PAM and remembered login. With `ALLOW_LOCAL_HTTP = yes` (default), permit local-only nonpersistent HTTP sessions and commands. Otherwise serve anonymous monitoring only over HTTP. Require verified canonical Origin and session-bound `X-CSRF-Token` for every POST. Accept UTF-8 URL-encoded and multipart scalar forms, no duplicate fields or uploads. Use no-store replies, host-only HttpOnly SameSite=Lax cookies scoped to the installation. Use Secure cookies on HTTPS and distinct session names and server-side scheme binding for HTTP. Never issue or redeem remembered login on HTTP. Strip untrusted forwarding headers. Never log secrets, prompts, answers, command bodies or plugin queries.

GET `master/auth/check` returns 200 and creates an anonymous CSRF context if needed. Reuse a valid context across tabs. Proposed success bodies for anonymous and authenticated states follow.

```json
{"SUCCESS":{"authenticated":false,"providers":["pam","local"],"principal":null,"csrf":"opaque-A","rememberEnabled":true,"canRestore":true}}
```

```json
{"SUCCESS":{"authenticated":true,"providers":["pam","local"],"principal":{"provider":"pam","user":"operator"},"csrf":"opaque-B","rememberEnabled":true,"canRestore":false}}
```

In `both` mode the server resolves the username before checking a password. An existing system identity takes precedence and must pass PAM and group checks. Only a confirmed absent system identity can use the local database. Never fall back after a failed check or lookup error. Do not offer a provider selector. Flag duplicate usernames during migration, especially on HTTP-only installations. Return concrete providers only. On HTTP suppress PAM and return rememberEnabled and canRestore as false. Never authenticate a shadowed local account over HTTP. Check never extends idle or redeems a cookie. Successful identity changes return 200 with the new check body and rotate session and CSRF. Replace legacy Logged In, OK and SECURITY strings at coordinated cutover. All routes below are POST relative to `master/`.

| Path | Fields and behavior |
| --- | --- |
| `login` | user, pass, remember. Omitted remember means false, otherwise `true` or `false`. Reject client provider overrides |
| `auth/continue` | challengeId and answer, same browser context. Proposed cancellation uses challengeId and `cancel=true` instead of answer and returns check state |
| `auth/restore` | No fields. Redeem once after check, issue session and rotate remembered credential |
| `auth/logout` | No fields. Revoke device family and session, expire credentials and establish anonymous context. GET returns 405 with Allow POST |
| `auth/revoke-all` | No fields. Require authentication, revoke all sessions and families for provider and canonical username |
| `cmd` | node and cmd. Return 200 with `{"SUCCESS":"T0s="}` for UTF-8 output OK encoded in standard Base64. Decode once as text |

PAM login or continuation may instead return HTTP 202.

```json
{"SUCCESS":{"challengeId":"opaque-C","prompt":"One-time code","echo":false}}
```

Bind to browser, CSRF, provider and original consent. Use a fresh single-use ID per prompt, two minutes total and five prompts maximum. Release helper on completion, cancellation, failure or timeout. No credentials before PAM authentication, account management, nonzero UID and primary or supplementary asl-web-ui membership succeed. Keep helper separate and privileged with bounded timeouts and verified Unix peer. Fail closed if unavailable.

Errors use e.g. `{"ERROR":"Denied","code":"denied"}`. Use generic login failures and throttle by verified source and account. HTTP 400 invalid_input, 401 invalid_credentials or session_expired, 403 denied or csrf_invalid, 404 not_found, 405 method_not_allowed, 429 throttled with Retry-After, 503 unavailable. Proposed 502 command_failed covers explicit backend errors. Timeout or disconnect after possible dispatch means outcome_unknown. Show uncertainty and never retry automatically. On expired session or stale CSRF, check again and restore once or prompt. Always require a fresh command confirmation.

### Authorization and persistence

Keep local users file on upgrades. Enforce current provider, account, restrictions and ownership on every protected use. Match restrictions by canonical username across providers. Listed accounts may operate only listed source nodes. Unlisted accounts remain unrestricted. Reject invalid restriction reloads atomically. Authenticate loopback command connections independently. Audit provider, principal, node, category and outcome.

Preserve [command form](../frontend/commands.ts) global then node templates, lowercase voter prefix filtering, first @ source and first % selected target. Bind preview and confirmation to immutable selections. Reject empty commands, controls including CR/LF and more than 256 characters. Preserve [multinode command permissions](../MODERNIZATION-DESIGN.md#multinode-command-permissions) for dashboard and plugin commands.

Only intentional authenticated activity resets 30-minute idle. Absolute lifetime is eight hours. Remember is unchecked and hidden when disabled. Fresh login without consent clears prior device persistence. With consent use independent random selector and 256-bit validator, service-private SQLite storing only validator digest and family metadata, fixed UTC expiry 30 days from issue. Recheck eligibility and restrictions before restore. Rotate atomically with constant-time comparison. Serialize restores across tabs and recheck inside the lock. Keep consumed digests to expiry. Confirmed reuse revokes family and derived sessions, including a racing winner if two requests actually redeem the same validator. A loser must never write cookies. Require fresh login after confirmed reuse.

Revoke on logout, administrative provider/user revocation, provider disablement, local password change or removal. Document explicit revocation after external password changes. Database failure denies remembered access, allow fresh nonpersistent login. Invalidate old sessions at upgrade. Roll back paired assets, proxy and service after revoking persistence.

## Minimum cross-component test vectors

| Input or transition | Required observation |
| --- | --- |
| `#2000,1999,2000,12x`, reverse discovery completion, shared owner | Two ordered valid panels, one invalid notice, one status socket. Removing 2000 leaves 1999 live |
| Both bases, weather both, theme toggle, pagehide/show, stalled reader | Two distinct requests per mount, no status reload, bounded queues and no retained retired callbacks |
| `//other/x`, `%2e%2e/x`, `a%2fb`, `?%6Eode=1` on a plugin path | Reject before fetch. Retain last good configuration |
| Lone Local Mix, missing next RSSI, wrong-node frame, empty recovery | No invented winner, null reading, stale indication, then no rows |
| Account limited to 2000 requesting form node 1999, invalid CSRF or expired login | Each denial produces zero AMI dispatches. Restore never resends |
| PAM and local same name, sixth prompt, missing helper, revoked group | No provider fallback or session on failure. Release pending conversations |
| Poll through idle limit, restart, simultaneous restore, day 30 boundary | Poll cannot extend session, one coordinated rotation, fixed expiry, replay revokes family |

Provider priority, session defaults, local HTTP compatibility, direct voter JSON cutover and removal of legacy iframe options are decided. Keep current command permissions. Upgrade frontend, server and bundled clients together at each protocol change.
