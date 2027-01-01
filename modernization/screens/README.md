# Phase 0 dashboard and voter baseline

Captured from checkout `51db82c` using Chromium 156.0.8078.159, at 1× device scale and 100% zoom. The four PNGs show the public, logged-out views for synthetic node 1999. All fixture data is invented. The unmodified source HTML exposes the package-time placeholders `@@HEAD-DEVELOP@@` and `@@COPYDATE@@`.

## Replay

1. Serve the repository's `web/` files at an isolated local origin, mapping `/css/custom.css` to the real `conf/custom.css`. Return each path's JSON response body from `http-responses.json`. The capture used Playwright routes at a reserved `.test` origin to replay these responses entirely in Chromium.
2. Keep both WebSockets open while taking screenshots. On `/ws/16700`, send the `payload` field of each `status-ws.json` entry as its own JSON text frame using its `delayMs` offset from connection. The first frame is idle and the second keys the network link from 2001. On `/ws/16702`, send `voter-ws.html` as a single text frame. Match `//ws/16702` too for a root-mounted voter page, which constructs a double slash. The voter HTML was produced by the existing AMI parser from `voter-ami.txt` with a fixed timestamp.
3. Open `/index.html` and `/voter.html#1999` at 360 × 800 and 1440 × 900. Capture after the dashboard shows “Transmit - Network Source” or the voter shows all four receiver bars. Keep the mobile menu in its default collapsed state.

## Observations

- At 360 px, the dashboard document is 451 px wide. Its last-receive column is beyond the initial viewport even though the desktop-only columns are hidden. The header stacks the node name, connection count, uptime, and controls.
- At 360 px, the voter fits the viewport. Receiver names stack above their bars and the two-column legend wraps. At 1440 px, receiver names sit beside their bars and both views show a persistent sidebar.
- The desktop dashboard displays the keyed link with a green row, the network transmit state with a pink banner, and separate columns for direction, connection state, and mode. The voter shows green voted, cyan mixed, blue standard, and red inactive receivers at both widths.
