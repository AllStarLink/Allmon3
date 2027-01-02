# Allmon3

![GitHub](https://img.shields.io/github/license/AllStarLink/Allmon3)

![Python](https://img.shields.io/badge/python-3670A0?style=for-the-badge&logo=python&logoColor=ffdd54) ![Bootstrap](https://img.shields.io/badge/bootstrap-%23563D7C.svg?style=for-the-badge&logo=bootstrap&logoColor=white)

Allmon is the standard web-based monitoring and management for the AllStarLink
application. Allmon3 is the next generation of the venerable Allmon2 that is
rewritten for performance, scalability, and responsiveness.

## Design Goals
Allmon3 features and functionality shall be governed by the following guidelines:

* Use of modern web responsive design for usability on all device form factors and screen sizes
* Clear separation between long-running tasks and client-based display updates
* Permit reduced workload on potentially slow repeater site links by cleanly supporting the ability to run only the pollers on the device controlling the repeater and run the dashboard in the cloud; easy prevention of unnecessary web traffic, spidering, etc.
* Prioritization of the common use cases of AllStarLink for feature enhancements

## Community
All code of Allmon3 not otherwise licensed (e.g., Bootstrap, etc.) is licensed
under the [GNU Affero General Public License v3](https://www.gnu.org/licenses/why-affero-gpl.html).
The choice of the AGPLv3 promotes giving back to the amateur radio and
ASL communities.

## Quickstart

Allmon3 is only supported on Debian 12 and 13 (or the Raspbian/Raspberry Pi OS
equivalent - e.g. "Raspbian 12").

Support for Debian 10 and Debian 11 ended with the release of AllStarLink v3
and Allmon3 v1.3.0. The last supported version is 1.2.1 which can be
observed at [branch 1.2.1](https://github.com/AllStarLink/Allmon3/tree/rel_1_2_1).

### Install
1. If not running an a system already running AlLStarLink software, install
the ASL software repository:

#### Debian 12
    ```bash
    cd /tmp
    wget https://repo.allstarlink.org/public/asl-apt-repos.deb12_all.deb
    sudo dpkg -i asl-apt-repos.deb12_all.deb
    sudo apt update
    ```

#### Debian 13
    ```bash
    cd /tmp
    wget https://repo.allstarlink.org/public/asl-apt-repos.deb12_all.deb
    sudo dpkg -i asl-apt-repos.deb12_all.deb
    sudo apt update
    ```

2. Install allmon3:

```bash
apt install allmon3
```

### Configure Allmon

1. Edit `/etc/allmon3/allmon3.ini` for the basic node configuration as explained in the file.

2. Edit `/etc/allmon3/web.ini` as desired.

3. Set a password for the default user allmon3:
```
allmon3-passwd allmon3
```

4. Enable and restart the services
```
systemctl enable allmon3
systemctl restart allmon3

```

5. Open your web browser to the IP or hostname - for example: http://192.0.2.10/allmon3/

# Configuration

## Node and Daemon Configuration
The stock configuration files are always available at `/usr/share/doc/allmon3/`
for recovery and documentation.

Edit `/etc/allmon3/allmon3.ini` for at least one ASL AMI interface.

Here's an example for monitoring three ASL Nodes:
```
[50815]
host=172.17.16.36
user=admin
pass=password

[460180]
host=172.17.16.217
user=admin
pass=password

[48496]
host=208.167.248.86
user=admin
pass=password
voters=48496
vpollinterval=1
```

After changing `allmon3.ini`, apply the configuration with `sudo systemctl reload allmon3`.

### Voter monitoring and upgrades

Open `voter.html#48496` to monitor the example voter. To display several
voters, separate their node numbers with commas in the bookmark. Set
`voters` on the AMI server that hosts them. The optional `vpollinterval`
is a positive number of seconds and defaults to one. To name the example
voter, add `48496 = Megavoter` under `[voter-titles]` in `web.ini`.

**Upgrade the daemon, web files and voter clients together.** Reload open
voter pages after the upgrade. The voter WebSocket now sends full JSON
snapshots instead of HTML. The dashboard status stream is unchanged.

External clients should read `SUCCESS` from `GET master/node/48496/voter`
relative to the installation directory. Check for `voterSchema` equal to
1 and connect to `ws/{voterport}` with the `allmon3.voter.v1` WebSocket
subprotocol. Use WSS over HTTPS. Discovery also returns `votertitle` and
`pollSeconds`. For a direct check on the server, run
`allmon3-voter-client 127.0.0.1 PORT` with the allocated voter port.

Each text message describes one node. For example, a mixed receiver
can have a valid reading without a winner.

```json
{"version":1,"node":48496,"state":"ok","clients":[{"id":"Local Mix","label":"Local","rssi":82,"voted":false,"mix":true,"inactive":false}]}
```

Match receivers by `id` and display `label` as plain text. RSSI ranges
from 0 through 255. A null reading is unavailable. A successful `empty`
snapshot clears the list. During `error` or `reconnecting`, the page marks
previous readings stale until a successful poll arrives.

## Sign-in

Allmon3 can use system accounts through PAM or its own password database.
An upgraded configuration without `AUTH_PROVIDER` uses `local`. New
configurations use `both`. Set `AUTH_PROVIDER = pam` to use system accounts
exclusively.

In `both` mode, an existing system username always uses PAM. It must pass
authentication and account checks and belong to the `asl-web-ui` group.
UID zero is ineligible. A shadowed local username cannot sign in using its
Allmon3 password, including on plain HTTP. Review duplicate usernames,
group membership and per-node restrictions before enabling PAM.

The packaged `allmon3-pam.socket` starts a dedicated helper on demand.
The daemon runs as `allmon3`. The helper uses `/etc/pam.d/allmon3`. Custom
PAM stacks should ask for the password before any other hidden prompt.
Allmon3 uses the entered password for that prompt and presents subsequent
prompts in the browser.

### HTTPS and remembered sign-in

PAM and **Remember me** require HTTPS. By default, HTTP allows local
password sign-in for compatibility and warns that the credentials are
sent in clear text. Set `ALLOW_LOCAL_HTTP = no` for anonymous monitoring
only over HTTP. Sessions expire after 30 minutes of inactivity or eight
hours since sign-in by default.

**Remember me** is optional and defaults to a 30-day lifetime from sign-in.
Allmon3 rotates the saved credential each time it restores a session.
**Logout** revokes the current browser's saved credential. **Log out
all devices** revokes all sessions and saved credentials for the account.
A simultaneous reuse of the same remembered credential can require a
fresh sign-in.

Set `REMEMBER_LOGIN = no` to disable remembered sign-in. The service
stores saved credential digests in `/var/lib/allmon3/remember.sqlite3`.
Keep the directory private to the `allmon3` service account. A fresh sign-in
without persistence is available if the database is unavailable.

After an external PAM password reset, revoke Allmon3 sessions and saved
credentials for the affected user. For example, run
`sudo -u allmon3 allmon3-revoke pam operator`.

Before rolling back to a package without PAM support, revoke saved sign-ins
and disable the PAM socket. Apply a runtime mask so the older package's
install script cannot restart the socket through the cached service definition.

```sh
sudo -u allmon3 allmon3-revoke --all
sudo systemctl stop allmon3.service
sudo systemctl disable --now allmon3-pam.socket
sudo systemctl mask --runtime allmon3-pam.socket
```

Restore the matching daemon, web assets, `web.ini` and reverse proxy
configuration together. After the downgrade, run
`sudo systemctl unmask --runtime allmon3-pam.socket` and verify the socket
is inactive. Retain the service-private database with its revoked credentials.

### Reverse proxy migration

Upgrade the daemon, web assets and proxy configuration together. Existing
browser sessions expire at the upgrade. Replace any custom rule that
forwards browser WebSockets directly to a numeric port. Both packaged
examples forward `master/` and `ws/` to the same loopback HTTP server.
Allmon3 permits only allocated monitoring ports on the public WebSocket
route. The internal command listener requires a service credential, so
the old direct command test client is retired.

Use `BASE_PATH = /allmon3/` with the packaged proxy examples. For an
installation mounted at the site root, use `BASE_PATH = /` and adjust the
proxy paths. Set `PUBLIC_ORIGIN` to the site's HTTPS origin, including a
nondefault port if used. Set `TRUSTED_PROXIES` to the exact peer addresses
that supply forwarding headers. The packaged examples replace incoming
forwarding headers with the proxy's verified client IP and request scheme.
If TLS terminates upstream, configure the last proxy to accept scheme
and client address information only from that trusted hop and to send a
single `X-Forwarded-Proto` and a single `X-Forwarded-For` value to Allmon3.

### Local passwords

Local usernames and password hashes are stored in `/etc/allmon3/users`.

Allmon3's user database is managed by `allmon3-passwd`. Adding a new user
or editing an existing user is the same command. If the user does not exist,
it will be added. If the user does exist, the password will be updated.
To add or edit a user's password:
```
$ sudo allmon3-passwd allmon3
Enter the password for allmon3: password
Confirm the password for allmon3: password
$
```

That's all there is to it. The `/etc/allmon3/users` file is readable to see that the
Argon2 hash changed for the user.

Deleting a user is simply adding the `--delete` flag to the command:

```
$ sudo allmon3-passwd --delete allmon3
```

After changing a user password, the Allmon3 daemon must be reloaded
with `systemctl reload allmon3`.

## Per-Node Restrictions for Users
Allmon3 implements a lightweight access control system to restrict commands
from certain users to certain nodes. Restrictions are configured in
`/etc/allmon3/user-restrictions`. Given that the average use case is
all users have similar access, the access control is implemented in
a named-restrictions model for least configuration complexity.

The logic is as follows when checking the restricted access list:

1. If the user is not listed in `user-restrictions` at all
than the user is permitted commands on all configured nodes.

2. If the user is listed in `user-restrictions` and is listed
as restricted to the node being commanded, the user is permitted
to issue the command.

3. If the user is listed in `user-restrictions` but the node
is not listed for that user, the user is prohibited from
issuing the command.

The format of the `user-restrictions` file is:

```
user1 | NODE[,NODE,NODE...]
user2 | NODE

```
Lines beginning with # are comments.

## Server Customization

Allmon3 has multiple configuration files to consider:

* `/etc/allmon3/web.ini` - Has four configuration sections - *web*,
*syscmds*, *node-overrides*, and *voter-titles*. The *web* section has the basic
customizations for the Allmon3 site. The *syscmds* section defines
the templates in the "system commands" menu. Add or remove as
desired. The token `@` will be expanded into the selected node
on which to execute the command. The *node-overrides* section
can be used to override information from the ASL phonebook. The *voter-titles*
section is used to set display names for voters.

When a dashboard is open, Allmon3 sends monitored and connected public node
numbers to `https://api.allstarlink.org/v1/directory/phonebook` in batches of
up to 100. Local overrides, private nodes and EchoLink connections skip this
lookup. All dashboards share a 60-minute in-memory cache, including missing
nodes. After expiry, the next observation triggers a fresh lookup. The dashboard
shows “Resolving...” during lookup. If the request fails or exceeds two seconds,
uncached public nodes show “Temporarily cannot resolve”. Allmon3 retries on
the first status poll after one minute. Status updates continue throughout.

* `/etc/allmon3/custom.css` loads last on both pages. The
[sample file](conf/custom.css) includes the original color variables
and examples for each appearance.

* `/etc/allmon3/menu.ini` - Allows for the customization of the
Allmon3 web menu. By default, the menu is a list of all nodes
found in `allmon3.ini`. Cutomized menus can be configured
as described in `menu.ini.example`.

### Dashboard and voter appearance

Choose **System** in the header to follow the browser's light or dark
preference, including changes while monitoring. **Light** and **Dark**
override that preference. The choice applies to both pages and other tabs
on the same origin. It stays independent of login. If the browser blocks
local storage, the choice lasts until the page reloads.

The Signal Network theme bundles Inter and Bootstrap. Fixed-width text uses the system monospace stack.
Keep site changes in `/etc/allmon3/custom.css`. When upgrading an edited
file, keep the declarations you intentionally customized. Remove copied
defaults for any colors you want to follow the new theme. A shared
`:root` override affects both appearances. Use
`:root[data-bs-theme="dark"]` or `:root[data-bs-theme="light"]` for one
appearance. Set text and background together and check both modes.

| Existing color variables | Where they apply |
| --- | --- |
| `--am3-navbar-*` | Top bar on both pages |
| `--am3-nodetitle-*` | Node and voter headings and toolbar hover |
| `--am3-conntable-header-*`, `--am3-conntable-border-color` | Connection table headings and rules |
| `--am3-conntable-conn-keyed-*`, `--am3-conntable-conn-noconn-*` | Receiving and connecting rows |
| `--am3-node-tx-*`, `--am3-node-no-tx-*` | Local, network, telemetry, remote playback and idle states |

# Using Nginx instead of Apache
Nginx can be used instead of Apache. Instead of using the `apache2`
package, install `nginx` using the above directions. After configuring
nginx, edit `/etc/nginx/sites-available/default` (or your preferred site
configuration) and add an `include` directive within the appropriate
`server { }` configuration block. For example:

```
server {
    listen 80 default_server;

    [... other stuff ...]

    include /etc/allmon3/nginx.conf;

    [... other stuff ...]
}
```

## Per-node plugins

See the [plugin development and installation guide](PLUGINS.md) for complete
examples using GET query parameters and the JavaScript SDK.

Serve plugin pages as administrator-controlled static files on the Allmon3
origin. The package ships an opt-in read-only node information example and a
node status command example. To enable the examples for node 1999, add these
options to its existing `allmon3.ini` section.

```ini
[1999]
plugin.node-info.url = plugins/node-info/index.html
plugin.node-info.location = before
plugin.node-command.url = plugins/node-command/index.html
plugin.node-command.location = after
```

Replace an old `iframepre` setting with a named URL and `location = before`.
Use `location = after` for `iframepost`. Allmon3 logs the obsolete key and
ignores its URL. Set `location = both` for independent instances in both
positions. Names are case-insensitive ASCII letters, digits, hyphens and
underscores. Each plugin requires one URL and one location. Their first
appearance sets the order within each slot. Older browsers without state-
preserving DOM moves may reload a retained plugin if you change the order of
selected nodes.

A URL like `plugins/custom/index.html?units=metric` is relative to the Allmon3
installation directory. A URL beginning with one slash is relative to the
site root. Use the final static-file URL or a directory URL with a trailing
slash. Existing query pairs are preserved. Allmon3 adds `node`, `cmdport`
and `embedloc`, so leave those names out of the configured URL. The
`cmdport` value is informational. Never place a password, token or other
secret in a plugin query.

Members in `multinodes` inherit the owner's plugins. Include the owner in
`multinodes` when its own status should be monitored. To replace the full list
for member 2000, add a `[2000]` section with `colocated_on = 1999` and its own
plugin options. To suppress all plugins for 2000, use `plugins = off` in that
member section. After editing, reload with `systemctl reload allmon3`. A
rejected definition leaves the active configuration in service.

Plugin scripts share the privileges of the Allmon3 origin and can act as a
signed-in operator. Keep plugin directories under administrator control and
serve only trusted static files there. Apply `Content-Security-Policy:
frame-ancestors 'self'; frame-src 'self'` and `Referrer-Policy: no-referrer`
to plugin files served outside the packaged web directory, including custom
root mounts. Keep external redirects out of plugin routes. Set your virtual
host and upstream access log formats to omit query strings and referrers for
plugin paths. Use `%U` for the path in Apache and `$uri` in nginx, in place of
the full request line or request URI.

Plugins can import `js/plugin-sdk.js` from the Allmon3 installation directory.
`getContext()` supplies the displayed node, owner port and slot. `getTheme()`
reads the current theme, `onThemeChange(callback)` returns an unsubscribe
function, and `resize()` requests a new height measurement.
`getLoginStatus()` checks the active session without restoring remembered
login. Call `sendCommand(command)` from an explicit operator action. It uses
the displayed node and returns either `{ok: true, output}` or
`{ok: false, status, code, message}`. Allmon3 applies the same per-node
authorization as the dashboard and sends no automatic retries.

# Install From Source
The Debian package is recommended. For source builds, install `make`,
`pandoc`, `nodejs` and `node-typescript` (4.8 or newer) on the build
machine. On the server, install `python3-aiohttp`, `python3-argon2`,
`python3-websockets`, `libpam0g` and `libpam-runtime`. Run `make` before serving a checkout. The generated browser
modules are excluded from Git. The packaged service does not require Node.js.
See the [frontend build and test instructions](modernization/frontend-build.md).

1. Create the `allmon3` user:
```
sudo useradd -r -U -d /nonexistent -s /usr/sbin/nologin allmon3
```

2. Run `make install` as root:
```bash
sudo make install
```

3. Configure the files as needed as described above.

4. Configure your webserver as appropriate. Supported
and tested webservers are Apache httpd 2.4.47 or newer and nginx 1.22 or newer
(what's default in Debian 12).

For Apache 2 the following modules are required:
```
sudo a2enmod headers proxy_http
```

Apache 2 is configured simply with:
```
sudo a2enconf allmon3
```

5. Install the service definitions and start Allmon3:
```
sudo install -m 0644 debian/allmon3.service debian/allmon3-pam.socket \
    debian/allmon3-pam@.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now allmon3-pam.socket allmon3.service
```

### Web security limits

Restricted accounts may issue recognized node-targeted rpt commands and
allowlist/denylist database commands for the selected node. Instance-wide and
unknown command forms require an unrestricted account.

The monitor gateway admits up to 256 connections globally and 32 per client IP,
including connections being established. Command requests are limited to 32
globally, with four active commands per account and per Asterisk node connection.
Requests beyond the HTTP limits receive HTTP 429. Anonymous command requests
are rejected before reading their bodies. Internal command workers separately
enforce four active operations per listener and 32 globally. Their reservations
remain held through AMI cleanup even when the HTTP caller disconnects, and
excess backend work is rejected without opening an AMI connection.

The dashboard CSP permits same-origin scripts and frames, blocks embedded
objects and base URL changes, and disallows inline scripts. Custom plugin pages
served under the supplied proxy configuration must use external same-origin
scripts.
