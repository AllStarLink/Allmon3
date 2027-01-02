# Allmon3 plugins

An Allmon3 plugin is a static web page displayed inside a node’s panel on the status dashboard. A plugin can show information about the displayed node or provide controls that use the operator’s Allmon3 session. A plugin can use ordinary HTML, CSS, and JavaScript. Allmon3 passes the node context in the iframe’s GET query string and provides an optional JavaScript SDK.

- [Try the bundled examples](#try-the-bundled-examples)
- [Configure plugins](#configure-plugins)
- [Read the GET query parameters](#read-the-get-query-parameters)
- [Use the JavaScript SDK](#use-the-javascript-sdk)
- [Install a custom plugin](#install-a-custom-plugin)
- [Test and troubleshoot](#test-and-troubleshoot)

## Try the bundled examples

On an installation with the new plugin support, open `/etc/allmon3/allmon3.ini`. Add the four `plugin.*` options to an existing node section, using your own node number in place of `1999`. Keep the node’s existing connection options.

```ini
[1999]
plugin.node-info.url = plugins/node-info/index.html
plugin.node-info.location = before
plugin.node-command.url = plugins/node-command/index.html
plugin.node-command.location = after
```

Reload the service and check the journal.

```sh
sudo systemctl reload allmon3
sudo journalctl -u allmon3 -n 30 --no-pager
```

Refresh the dashboard and select the node. **Node Info** should show `Node 1999 · before slot` between the node header and the status area. **Node Command** should show a **Show node status** button below the status and connections. Click it while signed in with permission for the node to run the read-only `rpt stats 1999` command. While signed out, the button asks you to sign in.

A successful service reload reconnects the monitor streams and invalidates in-memory sign-in sessions. Check your sign-in state before testing a command. A rejected reload leaves the last valid configuration in service and records the error in the journal.

The packaged examples are available in the source tree under [node-info](web/plugins/node-info/) and [node-command](web/plugins/node-command/).

## Configure plugins

Each `plugin.NAME` needs one `.url` and one `.location`. Names are case-insensitive and may contain ASCII letters, digits, hyphens, and underscores. The first occurrence of each name determines its order within a slot.

| Location | Where it appears |
| --- | --- |
| `before` | After the node header and above status and connections |
| `after` | Below status and connections |
| `both` | Two independent frames, one in each slot |

Choose either an installation-relative URL such as `plugins/weather/index.html` or a site-root-relative URL beginning with one slash, such as `/local-plugins/weather/index.html`. On an installation at `/allmon3/`, the first resolves to `/allmon3/plugins/weather/index.html`. The second resolves to `/local-plugins/weather/index.html`. Use the final static-file URL or a directory URL ending in `/` that serves the page. The plugin must share the dashboard’s scheme, hostname, and port.

Use query pairs for public plugin settings, such as `?units=metric&label=Local%20weather`. Allmon3 preserves those pairs, including repeated keys and their order. It uses its own `node`, `cmdport`, and `embedloc` keys. Leave those names out of the configured query, including case variations and percent-encoded spellings. Full URLs, `//` URLs, fragments, `.` and `..` path segments, and malformed escapes are rejected. Keep passwords, tokens, and other secrets out of URLs.

Allmon3 retains a frame while the node remains selected and its effective definition stays the same. Routine status updates leave the frame in place. **Reload plugin** restarts that frame, and deselecting the node removes its frames. Some older browsers reload a retained frame when selected nodes are reordered.

### Multinode installations

Members listed in `multinodes` inherit the owner’s plugin list. Include the owner in the list when you want to monitor the owner’s own status. This example uses the bundled plugins and assumes `[1999]` already has its connection settings.

```ini
[1999]
multinodes = 1999,2000,2001,2002
plugin.node-info.url = plugins/node-info/index.html
plugin.node-info.location = before

[2001]
colocated_on = 1999
plugin.node-command.url = plugins/node-command/index.html
plugin.node-command.location = after

[2002]
colocated_on = 1999
plugins = off
```

Nodes `1999` and `2000` show Node Info above status. Node `2001` gets its own full list and shows only Node Command below status. Node `2002` has no plugins. Use either `plugins = off` or a replacement list in a member section. The plugin’s `node` context identifies the displayed member. `cmdport` identifies the owner’s internal command port. The command API checks permissions for the displayed member and routes the request through the owner’s Asterisk connection.

### Migrate an existing iframe

Replace `iframepre` with a named plugin at `location = before`, or `iframepost` with one at `location = after`. Update the URL to the final same-origin page. Allmon3 logs the obsolete keys and ignores their URLs. Existing pages can keep using their own query parameters and can read the new context directly.

## Read the GET query parameters

For a plugin configured as `plugins/node-context/index.html?label=Repeater` on an installation under `/allmon3/`, an iframe for node `1999` might request this URL.

```text
/allmon3/plugins/node-context/index.html?label=Repeater&node=1999&cmdport=16701&embedloc=before
```

| Parameter | Meaning |
| --- | --- |
| `node` | The displayed AllStarLink node number, including a member number on a multinode system |
| `cmdport` | The owner’s internal Allmon3 command port, for information only. Use the SDK to submit commands. |
| `embedloc` | `before` or `after` for this instance. A `both` definition produces one of each. |

The iframe receives the query configured for its own URL plus these three keys. The parent dashboard’s query string is separate. Treat everything read from the URL as input the browser user can change.

Create `node-context/index.html` in your working directory.

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Node context</title>
  <script type="module" src="./node-context.js"></script>
</head>
<body>
  <p id="context" role="status">Open this page from an Allmon3 node dashboard.</p>
</body>
</html>
```

Create `node-context/node-context.js` alongside it. This example works without the SDK. It validates the fields it displays and uses `textContent` to render the label as plain text.

```js
const query = new URLSearchParams(window.location.search);
const node = query.get("node");
const cmdport = query.get("cmdport");
const slot = query.get("embedloc");
const label = query.get("label") || "Node";

if (/^[1-9][0-9]{0,9}$/.test(node ?? "") &&
    /^[1-9][0-9]{0,4}$/.test(cmdport ?? "") && Number(cmdport) <= 65535 &&
    (slot === "before" || slot === "after")) {
  document.querySelector("#context").textContent =
    `${label} ${node} · ${slot} slot · owner command port ${cmdport}`;
}
```

## Use the JavaScript SDK

`js/plugin-sdk.js` is an ES module in the Allmon3 installation directory. Import it from a separate JavaScript file loaded with `<script type="module">`. From `plugins/node-status/node-status.js`, the relative import `../../js/plugin-sdk.js` works whether the installation is mounted at `/` or `/allmon3/`. A plugin hosted elsewhere on the same origin can use the actual installation path, for example `/allmon3/js/plugin-sdk.js`.

| Export | Behavior |
| --- | --- |
| `getContext()` | Reads the iframe query and returns a frozen `{node, cmdport, embedloc}` object with numeric `node` and `cmdport`. Throws `TypeError` for missing, duplicated, or invalid reserved parameters. |
| `getTheme()` | Returns the current Allmon3 theme, `"light"` or `"dark"`. A standalone page without a theme falls back to light. |
| `onThemeChange(callback)` | Calls `callback(theme)` when the theme changes and returns a function to stop observing it. Read the initial value with `getTheme()`. |
| `resize()` | Requests a fresh frame-height measurement. Allmon3 also observes the page’s size and caps frame height at the viewport, so tall content can scroll inside the frame. |
| `getLoginStatus()` | Resolves to `true` for an active signed-in session and `false` when signed out or when the check fails. It checks the session without restoring a remembered login. |
| `sendCommand(command)` | Uses the displayed node from `getContext()`. Resolves to `{ok: true, output}` or `{ok: false, status, code, message}`. `status: 0` indicates a local or request failure without an HTTP error status. |

### Build a read-only node status panel

Create `node-status/index.html` in your working directory. It uses the stylesheet already shipped with Allmon3, and an external script.

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Node status command</title>
  <link rel="stylesheet" href="../../css/bootstrap.min.css">
  <script type="module" src="./node-status.js"></script>
</head>
<body class="p-2">
  <p id="context">Open this page from an Allmon3 node dashboard.</p>
  <button class="btn btn-primary" id="run" type="button" disabled>Show node status</button>
  <pre class="mt-2 mb-0 text-wrap text-break" id="result" role="status"></pre>
</body>
</html>
```

Create `node-status/node-status.js` alongside it.

```js
import { getContext, getTheme, onThemeChange, resize, sendCommand } from "../../js/plugin-sdk.js";

const context = document.querySelector("#context");
const button = document.querySelector("#run");
const result = document.querySelector("#result");

function initialize() {
  let nodeContext;
  try {
    nodeContext = getContext();
  } catch (error) {
    if (!(error instanceof TypeError)) throw error;
    return;
  }

  const { node, embedloc } = nodeContext;
  function showTheme(theme) {
    context.textContent = `Node ${node} · ${embedloc} slot · ${theme} theme`;
    resize();
  }

  showTheme(getTheme());
  onThemeChange(showTheme);

  button.disabled = false;
  button.addEventListener("click", async () => {
    button.disabled = true;
    result.textContent = "Loading node status…";
    resize();
    try {
      const response = await sendCommand(`rpt stats ${node}`);
      result.textContent = response.ok ? response.output || "Command completed." : response.message;
    } finally {
      button.disabled = false;
      resize();
    }
  });
}

initialize();
```

The dashboard sets `data-bs-theme` on the frame document’s root, so the bundled Bootstrap stylesheet follows the dashboard theme. For your own CSS, use that attribute to style light and dark variants. The theme observer above lives for the page’s lifetime. If you reinitialize an interface inside an existing document, call the unsubscribe function when you tear it down.

Call `sendCommand()` only in response to an explicit operator action. The SDK checks the active session on each call and submits an authenticated POST through Allmon3’s normal command endpoint with its CSRF token. Allmon3 applies the same per-node and command restrictions as the dashboard. `getLoginStatus()` is useful for a separate sign-in indicator, but the command call still needs its own session check because the session can change. The SDK sends no automatic retries. Display errors where the operator can see them, and construct commands from deliberate controls and validated input. See the [dashboard command restrictions](README.md#web-security-limits).

## Install a custom plugin

1. **Copy the static files.** For the packaged Apache or nginx layout, `/usr/share/allmon3` maps to `/allmon3/`. Run these commands from the directory where you created the two example folders. The files and directories are owned by root and readable by the web server.

   ```sh
   sudo install -d -m 0755 /usr/share/allmon3/plugins/node-context /usr/share/allmon3/plugins/node-status
   sudo install -m 0644 node-context/index.html node-context/node-context.js /usr/share/allmon3/plugins/node-context/
   sudo install -m 0644 node-status/index.html node-status/node-status.js /usr/share/allmon3/plugins/node-status/
   ```

2. **Register the pages.** Add these options to the existing node section in `/etc/allmon3/allmon3.ini`. Each page can be enabled independently.

   ```ini
   [1999]
   plugin.node-context.url = plugins/node-context/index.html?label=Repeater
   plugin.node-context.location = before
   plugin.node-status.url = plugins/node-status/index.html
   plugin.node-status.location = after
   ```

3. **Reload and open the node.** Run `sudo systemctl reload allmon3`, inspect the journal, and refresh the dashboard. To upgrade just the HTML, JS, or CSS, replace the static files and reload the frames. To disable a plugin, remove its two options and reload the service. On a multinode member, removing a replacement list restores inheritance. Use `plugins = off` to suppress all inherited plugins for that member.

For a custom web root, use the filesystem location behind your web server’s URL mapping. If you mount plugins outside the Allmon3 installation directory, adjust SDK and stylesheet paths accordingly. For a root-mounted Allmon3 installation, set `BASE_PATH = /` and use matching web server routes. See the [reverse proxy setup](README.md#reverse-proxy-migration) and the packaged [Apache](conf/allmon3.conf) and [nginx](conf/nginx.conf) examples.

### Serve plugins as trusted code

Plugin scripts share the Allmon3 origin and can act with a signed-in operator’s privileges. Serve only reviewed static files from directories controlled by the administrator. Keep user uploads and external redirects out of plugin routes.

The packaged routes send a Content Security Policy that allows same-origin external scripts and framing and blocks inline scripts. Put scripts in `.js` files and serve them with a JavaScript content type. For custom mounts, apply the same response headers to plugin pages.

```http
Content-Security-Policy: script-src 'self'; object-src 'none'; base-uri 'none'; frame-src 'self'; frame-ancestors 'self'
Referrer-Policy: no-referrer
```

Exclude query strings and referrers from plugin access logs at the virtual host and any upstream proxy. Use `%U` for the path in Apache logs and `$uri` in nginx logs in place of the full request line or request URI. Omit the referrer field in the plugin log format.

## Test and troubleshoot

- **Test a page by itself.** Open its served URL with sample query values, such as `/allmon3/plugins/node-context/index.html?label=Repeater&node=1999&cmdport=16701&embedloc=before`. This checks asset paths and rendering. Open it through the dashboard to test placement, live theme changes, and frame sizing. Use a test node for command checks.
- **No panel appears.** Check `master/node/1999/config` under the Allmon3 installation path in the browser’s Network tab. `SUCCESS.plugins` should contain the effective `name`, `url`, and `location` for that displayed node. If the list is empty or old, check the selected node, inheritance, and the service journal. `Configuration reload rejected` identifies an invalid section and key for plugin-definition errors.
- **The panel is blank or shows a web server error.** Use the Network tab to check the iframe’s final URL, HTTP status, and JS requests. Pay particular attention to missing files, directory redirects, and module requests that return HTML. Check the console for CSP or framing errors. Use **Reload plugin** after correcting the static page or its assets.
- **The wrong context is displayed.** Inspect the iframe URL, including `node` and `embedloc`. With `location = both`, each frame gets its own slot. Members of a multinode setup can share a command port while receiving different node numbers.
- **The command is denied.** Check whether the dashboard is signed in and whether the account can run the same command for the displayed node in the dashboard. On a shared Asterisk connection, test the owner and member separately. Check the returned error message before trying again.
- **Check ordinary dashboard use.** Change light and dark themes, try a narrow browser window, and switch between nodes. A plugin should fit its frame and retain its state through ordinary status updates. Verify command controls while signed out and with both permitted and restricted accounts if the site uses command restrictions.
