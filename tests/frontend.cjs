// Build first with make frontend. Run with node tests/frontend.cjs.
// Set NODE_PATH to a directory containing an existing playwright installation if needed.
// Set CHROMIUM to an installed Chromium executable to use it instead of Playwright's browser.
// Set FRONTEND_HTML_DIR to save the rendered dashboard and voter HTML for Nu validation.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const root = path.resolve(__dirname, "..");
const fixtures = path.join(root, "modernization", "screens");
const readJson = name => JSON.parse(fs.readFileSync(path.join(fixtures, name), "utf8"));
const http = readJson("http-responses.json");
const frames = readJson("status-ws.json")["/ws/16700"];
const voterFrame = require("./voter-ws.json");
const voterProtocol = "allmon3.voter.v1";
const origin = "http://allmon3-frontend.test";
const saveDir = process.env.FRONTEND_HTML_DIR;

async function installRoutes(context, mount, problems, scenario) {
    const secure = scenario.secure === true;
    const csrf = () => `csrf-${scenario.generation ?? 0}`;
    const auth = () => ({
        SUCCESS: {
            authenticated: scenario.authenticated,
            providers: secure ? ["pam", "local"] : ["local"],
            principal: scenario.authenticated ? { provider: secure ? "pam" : "local", user: "fixture" } : null,
            csrf: csrf(),
            rememberEnabled: secure,
            rememberDays: secure ? 30 : 0,
            canRestore: secure && !scenario.authenticated && scenario.remembered === true,
        },
    });
    function changeIdentity(authenticated) {
        scenario.generation = (scenario.generation ?? 0) + 1;
        scenario.authenticated = authenticated;
        return auth();
    }
    function localPath(url, scheme) {
        const parsed = new URL(url);
        if (parsed.origin !== origin.replace("http:", scheme) || !parsed.pathname.startsWith(mount)) {
            problems.push(`Unexpected request outside mount: ${url}`);
            return;
        }
        return "/" + parsed.pathname.slice(mount.length);
    }

    await context.route("**/*", async route => {
        const request = route.request();
        const pathname = localPath(request.url(), secure ? "https:" : "http:");
        if (pathname === undefined) return route.abort();
        const method = request.method();
        if (pathname === "/master/auth/check" && method === "GET") {
            return route.fulfill({ json: auth() });
        }
        if (method === "POST" && request.headers().origin !== new URL(request.url()).origin) {
            problems.push(`Missing or unexpected Origin for ${pathname}`);
            return route.fulfill({ status: 403 });
        }
        if (method === "POST" && request.headers()["x-csrf-token"] !== csrf()) {
            problems.push(`Missing or unexpected CSRF token for ${pathname}`);
            return route.fulfill({ status: 403, json: { code: "csrf_invalid" } });
        }
        if (pathname === "/master/login" && method === "POST") {
            const login = new URLSearchParams(request.postData());
            if (login.get("user") === "fixture" && login.get("pass") === "synthetic" &&
                login.get("remember") === String(secure) && !login.has("provider")) {
                if (secure) {
                    return route.fulfill({ status: 202, json: {
                        SUCCESS: { challengeId: "challenge-1", prompt: "One-time code <b>fixture</b>", echo: false },
                    } });
                }
                return route.fulfill({ json: changeIdentity(true) });
            }
            problems.push("Unexpected synthetic login form");
            return route.fulfill({ status: 400 });
        }
        if (pathname === "/master/auth/continue" && method === "POST") {
            const form = new URLSearchParams(request.postData());
            if (form.get("challengeId") === "challenge-1" && form.get("cancel") === "true" && !form.has("answer")) {
                scenario.cancelled = (scenario.cancelled ?? 0) + 1;
                return route.fulfill({ json: auth() });
            }
            if (form.get("challengeId") === "challenge-1" && form.get("answer") === "123456") {
                return route.fulfill({ status: 202, json: {
                    SUCCESS: { challengeId: "challenge-2", prompt: "Enter confirmation word", echo: true },
                } });
            }
            if (form.get("challengeId") === "challenge-2" && form.get("answer") === "yes") {
                scenario.remembered = true;
                return route.fulfill({ json: changeIdentity(true) });
            }
            problems.push("Unexpected synthetic challenge response");
            return route.fulfill({ status: 400 });
        }
        if (pathname === "/master/auth/restore" && method === "POST") {
            scenario.restores = (scenario.restores ?? 0) + 1;
            if (!secure || scenario.authenticated || !scenario.remembered) {
                problems.push("Unexpected restore attempt");
                return route.fulfill({ status: 401, json: { code: "session_expired" } });
            }
            await new Promise(resolve => setTimeout(resolve, 100));
            return route.fulfill({ json: changeIdentity(true) });
        }
        if (["/master/auth/logout", "/master/auth/revoke-all"].includes(pathname) && method === "POST") {
            scenario.revokedAll = pathname.endsWith("/revoke-all");
            scenario.remembered = false;
            return route.fulfill({ json: changeIdentity(false) });
        }
        if (pathname === "/master/cmd" && method === "POST") {
            scenario.commandAttempts = (scenario.commandAttempts ?? 0) + 1;
            if (scenario.denyCommand) {
                return route.fulfill({ status: 403, json: { code: "denied", ERROR: "Denied" } });
            }
            if (scenario.expireCommand) {
                scenario.expireCommand = false;
                changeIdentity(false);
                return route.fulfill({ status: 401, json: { code: "session_expired" } });
            }
            if (scenario.authenticated) {
                scenario.commands.push(Object.fromEntries(new URLSearchParams(request.postData())));
                if (scenario.unknownCommand) {
                    return route.fulfill({ status: 503, json: { code: "outcome_unknown" } });
                }
                return route.fulfill({ json: { SUCCESS: Buffer.from("Synthetic command output").toString("base64") } });
            }
        }
        if (pathname === "/master/ui/custom/commands" && method === "GET") {
            return route.fulfill({ json: { SUCCESS: { "rpt stats @": "Show Node Status" } } });
        }
        if (pathname === "/master/ui/custom/nodecommands/1999" && method === "GET") {
            return route.fulfill({ json: { SUCCESS: {} } });
        }
        if (scenario.plugins && /^\/master\/node\/(1999|2000)\/config$/.test(pathname) && method === "GET") {
            return route.fulfill({ json: { SUCCESS: {
                statport: 16700, cmdport: 16701, plugins: scenario.plugins,
                iframepre: "retired.html", iframepost: "retired.html",
            } } });
        }
        if (scenario.plugins && pathname.startsWith("/plugins/")) {
            scenario.pluginRequests.push(new URL(request.url()));
            if (pathname === "/plugins/redirect.html") {
                return route.fulfill({ status: 302, headers: { location: "http://outside.example.test/" } });
            }
        }
        if (pathname === "/master/node/987654/config" && method === "GET") {
            return route.fulfill({ status: 404, json: { ERROR: "Unknown node" } });
        }
        if (pathname === "/master/node/1999/voter" && method === "GET") {
            scenario.voterDiscoveries = (scenario.voterDiscoveries ?? 0) + 1;
            const discovery = { ...http[pathname].SUCCESS, pollSeconds: 0.5 };
            if (!scenario.legacyVoterDiscovery) discovery.voterSchema = 1;
            return route.fulfill({ json: { SUCCESS: discovery } });
        }
        if (method === "GET" && Object.hasOwn(http, pathname)) {
            return route.fulfill({ json: http[pathname] });
        }
        const relative = pathname === "/" ? "index.html" : pathname.slice(1);
        if (pathname === "/css/custom.css" && scenario.customTheme) {
            const custom = fs.readFileSync(path.join(root, "conf", "custom.css"), "utf8");
            return route.fulfill({
                contentType: "text/css",
                body: custom + '\n:root[data-bs-theme="dark"] { --am3-navbar-background: rgb(9, 22, 31); }',
            });
        }
        const web = path.join(root, "web");
        if (pathname === "/voter.html" && new URL(request.url()).searchParams.has("missing-protocol")) {
            // Playwright normally selects the first offered protocol on a synthetic route.
            // Model a server upgrade without a selected protocol for this page only.
            const html = fs.readFileSync(path.join(web, "voter.html"), "utf8");
            const mock = `<script>
                window.WebSocket = new Proxy(window.WebSocket, {
                    construct(Socket, args) {
                        const socket = new Socket(...args);
                        Object.defineProperty(socket, "protocol", {
                            get() { return ""; },
                            set() {},
                        });
                        return socket;
                    },
                });
            </script>`;
            return route.fulfill({ contentType: "text/html", body: html.replace("<head>", "<head>" + mock) });
        }
        const asset = pathname === "/css/custom.css"
            ? path.join(root, "conf", "custom.css")
            : path.resolve(web, relative);
        if (method === "GET" && (asset.startsWith(web + path.sep) || pathname === "/css/custom.css")
            && fs.existsSync(asset) && fs.statSync(asset).isFile()) {
            return route.fulfill({ path: asset, headers: { "Referrer-Policy": "no-referrer" } });
        }
        problems.push(`Unexpected ${method} ${request.url()}`);
        return route.fulfill({ status: 404 });
    });

    await context.routeWebSocket("**/*", async socket => {
        const pathname = localPath(socket.url(), secure ? "wss:" : "ws:");
        switch (pathname) {
        case "/ws/16700":
            scenario.statusSocket = socket;
            scenario.statusConnections = (scenario.statusConnections ?? 0) + 1;
            for (const frame of frames) {
                socket.send(JSON.stringify(frame.payload));
            }
            break;
        case "/ws/16702":
            scenario.voterSocket = socket;
            scenario.voterOffers.push(socket.protocols());
            socket.send(JSON.stringify(voterFrame));
            break;
        default:
            problems.push(`Unexpected WebSocket: ${socket.url()}`);
            await socket.close();
        }
    });
}

async function checkVoterReadings(voter) {
    await voter.locator(".progress-bar.bg-success").waitFor();
    assert.equal(await voter.getByRole("meter").count(), 4);
    for (const [name, value, width, color] of [
        ["North Hill", 255, 100, "success"],
        ["South Valley", 82, 38.7, "info"],
        ["East Ridge", 254, 98.9, "primary"],
        ["Remote Test", 0, 10, "danger"],
    ]) {
        const meter = voter.getByRole("meter", { name: `${name} RSSI`, exact: true });
        assert.equal(await meter.getAttribute("aria-valuenow"), String(value));
        assert.equal(await meter.getAttribute("aria-valuemin"), "0");
        assert.equal(await meter.getAttribute("aria-valuemax"), "255");
        const bar = meter.locator(`.progress-bar.bg-${color}`);
        const widthPercent = await bar.evaluate(element => parseFloat(element.style.width));
        assert.ok(Math.abs(widthPercent - width) < 0.01, `${name} meter width was ${widthPercent}%`);
    }
}

async function checkVoterV1(page, base, voter, scenario) {
    assert.deepEqual(scenario.voterOffers, [[voterProtocol]]);
    const socket = scenario.voterSocket;
    const send = frame => socket.send(JSON.stringify(frame));
    const rows = voter.locator(".am3-voter-row");
    const stale = voter.getByText(/Showing last known readings/);
    const label = "<b>Local & Remote</b>";
    const clients = [
        { id: "Local Mix", label, rssi: 82, voted: false, mix: true, inactive: false },
        { id: "Spare", label: "Spare", rssi: null, voted: false, mix: false, inactive: false },
    ];
    send({ ...voterFrame, clients, additive: true });
    await voter.getByText(label, { exact: true }).waitFor();
    assert.equal(await rows.count(), 2);
    assert.equal(await voter.getByRole("meter").count(), 1);
    assert.deepEqual(await rows.locator(".am3-peer-label").allTextContents(), ["Mixed", "Standard"]);
    await voter.getByText("Unavailable", { exact: true }).waitFor();
    assert.equal(await voter.locator(".progress-bar.bg-success").count(), 0);

    socket.send("<div><b>Legacy HTML</b></div>");
    await voter.getByText(/invalid voter response/i).waitFor();
    assert.equal(await voter.getByText("Legacy HTML", { exact: true }).count(), 0);
    send({ ...voterFrame, clients });
    await stale.waitFor({ state: "hidden" });

    send({ ...voterFrame, node: 2000 });
    await stale.waitFor();
    await voter.getByText(label, { exact: true }).waitFor();
    send({ ...voterFrame, clients: [{ ...clients[0], voted: true, inactive: true }] });
    await voter.getByText("Voted · Mixed · Inactive", { exact: true }).waitFor();
    assert.equal(await rows.count(), 1);
    await stale.waitFor({ state: "hidden" });
    send({ ...voterFrame, clients: [clients[0], { ...clients[1], rssi: 256 }] });
    await voter.getByText(/invalid voter response/i).waitFor();
    assert.equal(await rows.count(), 1, "An invalid client must invalidate the entire snapshot");

    const reconnecting = { ...voterFrame, state: "reconnecting", clients: [] };
    const amiRecovery = voter.getByText(/reconnecting to AMI/i);
    const recoveryDiscoveries = scenario.voterDiscoveries;
    send(reconnecting);
    await amiRecovery.waitFor();
    for (let interval = 0; interval < 2; interval++) {
        await page.clock.fastForward(3_000);
        await amiRecovery.waitFor();
        send(reconnecting);
    }
    assert.equal(scenario.voterDiscoveries, recoveryDiscoveries);
    assert.equal(scenario.voterSocket, socket);
    assert.equal(await rows.count(), 1);
    send({ ...voterFrame, state: "error", clients: [] });
    await voter.getByText(/could not read the voter/i).waitFor();
    send({ ...voterFrame, state: "empty", clients: [] });
    await voter.getByText("No voter receivers.", { exact: true }).waitFor();
    assert.equal(await rows.count(), 0);
    await stale.waitFor({ state: "hidden" });

    send(voterFrame);
    await checkVoterReadings(voter);
    const oldDiscoveries = scenario.voterDiscoveries;
    await socket.close();
    await voter.getByText(/voter websocket closed/i).waitFor();
    assert.equal(await rows.count(), 4);
    await page.clock.fastForward(1_000);
    await voter.getByText(/voter websocket closed/i).waitFor({ state: "hidden" });
    assert.equal(scenario.voterDiscoveries, oldDiscoveries + 1);
    assert.notEqual(scenario.voterSocket, socket);

    scenario.voterSocket.send(JSON.stringify({ ...voterFrame, version: 2 }));
    const compatibility = voter.getByText(/upgrade|reload/i);
    await compatibility.waitFor();
    assert.equal(await rows.count(), 4);
    const discoveries = scenario.voterDiscoveries;
    await page.clock.fastForward(35_000);
    assert.equal(scenario.voterDiscoveries, discoveries, "An incompatible version must stop retries");

    scenario.legacyVoterDiscovery = true;
    const offers = scenario.voterOffers.length;
    await page.reload();
    await compatibility.waitFor();
    assert.equal(scenario.voterOffers.length, offers);
    scenario.legacyVoterDiscovery = false;
    await page.goto(base + "voter.html?missing-protocol#1999");
    await compatibility.waitFor();
    assert.equal(await rows.count(), 0);
    assert.deepEqual(scenario.voterOffers.slice(offers), [[voterProtocol]]);

    const before = scenario.voterDiscoveries;
    await page.goto(base + "voter.html");
    await voter.getByText(/at least one node ID/i).waitFor();
    assert.equal(scenario.voterDiscoveries, before);
    assert.equal(scenario.voterOffers.length, offers + 1);
}

async function checkWidth(page, label) {
    const dimensions = await page.evaluate(() => ({
        content: document.documentElement.scrollWidth,
        viewport: document.documentElement.clientWidth,
    }));
    assert.ok(dimensions.content <= dimensions.viewport,
        `${label}: document is ${dimensions.content}px wide in a ${dimensions.viewport}px viewport`);
}

async function save(page, name, mount, width) {
    if (saveDir) {
        const prefix = mount === "/" ? "root" : "allmon3";
        fs.writeFileSync(path.join(saveDir, `${prefix}-${name}-${width}.html`), await page.content());
    }
}

async function expectTheme(page, theme) {
    await page.waitForFunction(value => document.documentElement.dataset.bsTheme === value, theme);
}

async function checkTheme(page, context, base, mount, width, scenario) {
    const choice = page.locator("#am3-theme");
    const options = page.locator("#am3-theme-options");
    await expectTheme(page, "light");
    assert.equal(await choice.getAttribute("aria-label"), "Appearance: System");
    assert.equal(await choice.locator("use").getAttribute("href"), "img/appearance.svg#system");
    await choice.focus();
    await page.keyboard.press("ArrowDown");
    await options.waitFor();
    assert.equal(await options.getByRole("button", { name: "System", pressed: true }).count(), 1);
    await page.waitForFunction(() =>
        Array.from(document.querySelectorAll("#am3-theme-options use")).every(icon => icon.getBBox().width > 0));
    await checkWidth(page, `${mount}appearance dropdown ${width}`);
    await page.keyboard.press("Escape");
    await options.waitFor({ state: "hidden" });
    assert.equal(await choice.evaluate(button => button === document.activeElement), true);
    await page.emulateMedia({ colorScheme: "dark" });
    await expectTheme(page, "dark");
    await checkWidth(page, `${mount}dark voter ${width}`);
    await save(page, "voter-dark", mount, width);
    if (scenario.customTheme) {
        assert.equal(await page.locator(".navbar-dark").evaluate(header =>
            getComputedStyle(header).backgroundColor), "rgb(9, 22, 31)");
    }
    if (width !== 1440) {
        await page.emulateMedia({ colorScheme: "light" });
        await expectTheme(page, "light");
        return;
    }

    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("Enter");
    await options.waitFor({ state: "hidden" });
    assert.equal(await choice.getAttribute("aria-label"), "Appearance: Dark");
    assert.equal(await choice.locator("use").getAttribute("href"), "img/appearance.svg#dark");
    assert.equal(await choice.evaluate(button => button === document.activeElement), true);
    await page.emulateMedia({ colorScheme: "light" });
    await expectTheme(page, "dark");

    if (scenario.blockedTheme) {
        await page.reload();
        await expectTheme(page, "light");
        assert.equal(await choice.getAttribute("aria-label"), "Appearance: System");
        return;
    }

    assert.equal(await page.evaluate(() => localStorage.getItem("allmon3.theme")), "dark");
    await page.reload();
    await expectTheme(page, "dark");
    assert.equal(await choice.getAttribute("aria-label"), "Appearance: Dark");

    const other = await context.newPage();
    await other.goto(base);
    await expectTheme(other, "dark");
    const otherChoice = other.locator("#am3-theme");
    assert.equal(await otherChoice.getAttribute("aria-label"), "Appearance: Dark");
    await otherChoice.click();
    await other.getByRole("button", { name: "Light", exact: true }).click();
    await expectTheme(page, "light");
    assert.equal(await choice.getAttribute("aria-label"), "Appearance: Light");
    await otherChoice.click();
    await other.getByRole("button", { name: "System", exact: true }).click();
    await page.waitForFunction(() => document.querySelector("#am3-theme").getAttribute("aria-label") === "Appearance: System");
    await page.emulateMedia({ colorScheme: "dark" });
    await expectTheme(page, "dark");
    await other.close();
}

async function checkMobileLinkDetails(page, dashboard, width) {
    const link = dashboard.getByRole("row").filter({
        has: page.getByRole("rowheader", { name: "Select node 2001 as a command target", exact: true }),
    });
    const summary = link.locator('summary[aria-label="Link details for 2001"]');
    const details = link.locator("details");
    const connectionTime = details.getByText("01:15:03", { exact: true });
    const connectionState = details.getByText("ESTABLISHED", { exact: true });
    if (width >= 992) {
        await summary.waitFor({ state: "hidden" });
        return;
    }
    await summary.waitFor();
    await connectionState.waitFor({ state: "hidden" });
    await summary.focus();
    await page.keyboard.press("Enter");
    await connectionState.waitFor();
    await connectionTime.waitFor({ state: width < 768 ? "visible" : "hidden" });
    await checkWidth(page, "Open mobile connection details");
    await page.keyboard.press("Space");
    await connectionState.waitFor({ state: "hidden" });
    assert.equal(await summary.evaluate(element => element === document.activeElement), true);
}

async function checkHealthAnnouncements(page, dashboard, socket) {
    const health = dashboard.locator(".am3-panel-identity").getByRole("status");
    await health.waitFor();
    assert.equal(await health.textContent(), "Node 1999: live.");
    await health.evaluate(element => {
        const updates = [];
        const observer = new MutationObserver(() => updates.push(element.textContent));
        observer.observe(element, { childList: true, characterData: true, subtree: true });
        window.fixtureHealthUpdates = updates;
    });

    const interruption = JSON.stringify({ 1999: "ERROR", ERROR: "Synthetic status interruption" });
    socket.send(interruption);
    await dashboard.getByText("Synthetic status interruption").waitFor();
    socket.send(interruption);
    const recovered = structuredClone(frames.at(-1).payload);
    socket.send(JSON.stringify(recovered));
    await dashboard.getByText("Synthetic status interruption").waitFor({ state: "hidden" });
    recovered["1999"].CONNS["2001"].DESC = "Hilltop Hub after recovery";
    socket.send(JSON.stringify(recovered));
    await dashboard.getByText("Hilltop Hub after recovery", { exact: true }).waitFor();
    assert.deepEqual(await page.evaluate(() => window.fixtureHealthUpdates), ["Node 1999: stale.", "Node 1999: live data restored."]);
}

async function checkViewport(browser, mount, width) {
    const context = await browser.newContext({
        viewport: { width, height: 900 },
        serviceWorkers: "block",
        reducedMotion: "reduce",
        colorScheme: "light",
    });
    const problems = [];
    const scenario = {
        authenticated: false,
        commands: [],
        voterOffers: [],
        customTheme: mount === "/" && width === 1440,
        blockedTheme: mount === "/allmon3/" && width === 1440,
    };
    try {
        if (scenario.blockedTheme) {
            await context.addInitScript(() => {
                Object.defineProperty(window, "localStorage", {
                    get() { throw new DOMException("Fixture blocks storage", "SecurityError"); },
                });
            });
        }
        await installRoutes(context, mount, problems, scenario);
        const page = await context.newPage();
        page.setDefaultTimeout(7000);
        page.on("pageerror", error => problems.push(error.message));
        const legacyPolling = mount === "/" && width === 360;
        if (width === 360) await page.clock.install();
        const base = origin + mount;
        const dashboard = page.locator("#asl-statmon-dashboard-area");
        await page.goto(base);
        const csp = await page.evaluate(async () => {
            window.cspProbe = false;
            const script = document.createElement("script");
            script.textContent = "window.cspProbe = true";
            document.head.append(script);
            const base = document.createElement("base");
            base.href = "https://outside.example.test/";
            document.head.append(base);
            const result = { executed: window.cspProbe, base: document.baseURI };
            script.remove();
            base.remove();
            return result;
        });
        assert.equal(csp.executed, false);
        assert.ok(csp.base.startsWith(base));
        await dashboard.getByText("Transmit - Network Source").waitFor();
        await dashboard.getByText("Hilltop Hub", { exact: true }).waitFor();
        assert.equal(await dashboard.locator("tbody tr:visible").count(), 4);
        await page.locator("body.logged-out").waitFor();
        const lookup = structuredClone(frames.at(-1).payload);
        for (const description of ["Resolving...", "Temporarily cannot resolve", "Resolving...", "Hilltop Hub"]) {
            lookup["1999"].CONNS["2001"].DESC = description;
            scenario.statusSocket.send(JSON.stringify(lookup));
            await dashboard.locator("tbody").getByText(description, { exact: true }).waitFor();
            await dashboard.getByText("Transmit - Network Source").waitFor();
            assert.equal(await dashboard.locator("tbody tr:visible").count(), 4);
            await checkWidth(page, `${mount}phonebook ${description} ${width}`);
        }
        await checkWidth(page, `${mount}dashboard ${width}`);
        await save(page, "dashboard", mount, width);
        await expectTheme(page, "light");
        await page.emulateMedia({ colorScheme: "dark" });
        await expectTheme(page, "dark");
        await checkWidth(page, `${mount}dark dashboard ${width}`);
        await save(page, "dashboard-dark", mount, width);
        await page.emulateMedia({ colorScheme: "light" });
        await expectTheme(page, "light");

        await checkMobileLinkDetails(page, dashboard, width);

        if (legacyPolling) {
            const originalSocket = scenario.statusSocket;
            const stale = dashboard.getByText(/No recent data from the node/);
            await page.clock.fastForward(60_000);
            await stale.waitFor();
            await dashboard.getByText("Hilltop Hub", { exact: true }).waitFor();
            await page.clock.fastForward(30_000);
            assert.equal(scenario.statusSocket, originalSocket, "Legacy polling must retain the open socket");
            const lateFrame = structuredClone(frames.at(-1).payload);
            lateFrame["1999"].CONNS["2001"].DESC = "Hilltop Hub after 90 seconds";
            originalSocket.send(JSON.stringify(lateFrame));
            await dashboard.getByText("Hilltop Hub after 90 seconds", { exact: true }).waitFor();
            await stale.waitFor({ state: "hidden" });
        }

        if (width < 992) {
            const toggle = page.getByRole("button", { name: "Toggle navigation" });
            assert.equal(await toggle.getAttribute("aria-expanded"), "false");
            await toggle.focus();
            await page.keyboard.press("Enter");
            await page.locator("#sidebarMenu.show").waitFor();
            assert.equal(await toggle.getAttribute("aria-expanded"), "true");
        }
        const menu = page.getByRole("button", { name: "Monitoring" });
        await menu.focus();
        await page.keyboard.press("Enter");
        const voterLink = page.getByRole("link", { name: "Receiver Voting" });
        await voterLink.waitFor();
        await page.keyboard.press("Escape");
        assert.equal(await menu.getAttribute("aria-expanded"), "false");
        assert.equal(await menu.evaluate(button => button === document.activeElement), true);
        await page.keyboard.press("Enter");
        await page.getByRole("link", { name: "Node 1999" }).focus();
        await page.keyboard.press("Enter");
        await page.waitForURL(base + "index.html#1999");
        await dashboard.getByText("Transmit - Network Source").waitFor();

        if (width === 1024) {
            await page.getByRole("button", { name: "Login", exact: true }).click();
            const login = page.locator("#loginModal");
            await login.getByText(/HTTP is unencrypted/).waitFor();
            assert.equal(await login.locator("#am3-remember").isVisible(), false);
            await login.locator("#user").fill("fixture");
            await login.locator("#pass").fill("synthetic");
            await login.getByRole("button", { name: "Login", exact: true }).click();
            await login.waitFor({ state: "hidden" });
            await page.locator("body.logged-in").waitFor();

            const unlink = dashboard.getByRole("button", { name: "Unlink Node 2001" });
            await unlink.focus();
            const updated = structuredClone(frames.at(-1).payload);
            updated["1999"].CONNS["2002"].SSK = 1;
            scenario.statusSocket.send(JSON.stringify(updated));
            await page.waitForFunction(() =>
                document.querySelector("#asl-statmon-dashboard-area tbody tr th")?.textContent === "2002");
            assert.equal(await unlink.evaluate(button => button === document.activeElement), true);
            await checkWidth(page, `${mount}authenticated dashboard ${width}`);
            await save(page, "dashboard-authenticated", mount, width);
            await dashboard.getByRole("button", { name: "Manage Node 1999 Commands" }).click();
            await page.locator("#cmf-cmd-node-select").selectOption("custom");
            await page.locator("#cmf-cmd-node-cmd").fill("rpt stats 1999");
            page.once("dialog", dialog => dialog.accept());
            await page.locator("#cmd-exec-btn").click();
            await page.getByText("Synthetic command output", { exact: true }).waitFor();
            assert.equal(scenario.commands.length, 1);
            assert.equal(scenario.commands[0].node, "1999");
            assert.equal(scenario.commands[0].cmd, "rpt stats 1999");
            await page.keyboard.press("Escape");
            await page.locator("#commandModal").waitFor({ state: "hidden" });

            await page.getByRole("button", { name: "Logout", exact: true }).click();
            const logout = page.locator("#logoutModal");
            await logout.getByRole("button", { name: "Logout", exact: true }).click();
            await logout.waitFor({ state: "hidden" });
            await page.locator("body.logged-out").waitFor();
            await unlink.waitFor({ state: "detached" });
        }

        if (width === 360) {
            await checkHealthAnnouncements(page, dashboard, scenario.statusSocket);
        }

        await page.goto(base + "voter.html#1999");
        const voter = page.locator("#asl-votermon-area");
        await checkVoterReadings(voter);
        await checkWidth(page, `${mount}voter ${width}`);
        await save(page, "voter", mount, width);
        await checkTheme(page, context, base, mount, width, scenario);

        if (width === 360) {
            await checkVoterV1(page, base, voter, scenario);
            await page.goto(base + "index.html#987654");
            await dashboard.getByText(/monitor configuration from the API/i).waitFor();
        }
    } finally {
        await context.close();
    }
    assert.deepEqual(problems, [], `Unexpected requests or page errors for ${mount} at ${width}px`);
    console.log(`Verified ${mount}dashboard and voter at ${width}px`);
}

async function checkSecureAuthentication(browser) {
    const context = await browser.newContext({ reducedMotion: "reduce" });
    const problems = [];
    const scenario = { secure: true, authenticated: false, remembered: true, commands: [], voterOffers: [] };
    const base = origin.replace("http:", "https:") + "/allmon3/";
    try {
        await installRoutes(context, "/allmon3/", problems, scenario);
        const pages = await Promise.all([context.newPage(), context.newPage()]);
        for (const page of pages) page.on("pageerror", error => problems.push(error.message));
        await Promise.all(pages.map(page => page.goto(base + "index.html#1999")));
        await Promise.all(pages.map(page => page.locator("body.logged-in").waitFor()));
        assert.equal(scenario.restores, 1, "Both tabs share one restore");

        const [page] = pages;
        const logout = page.locator("#logoutModal");
        await page.locator("#am3-logout").click();
        await logout.getByRole("button", { name: "Log out all devices" }).click();
        await logout.waitFor({ state: "hidden" });
        assert.equal(scenario.revokedAll, true);

        const login = page.locator("#loginModal");
        async function startPAM() {
            await page.locator("#am3-login").click();
            const remember = login.getByRole("checkbox", { name: "Remember me for 30 days" });
            assert.equal(await remember.isChecked(), false);
            assert.equal(await login.locator("#am3-http-warning").isVisible(), false);
            await remember.check();
            await login.locator("#user").fill("fixture");
            await login.locator("#pass").fill("synthetic");
            await login.getByRole("button", { name: "Login", exact: true }).click();
            const answer = login.getByLabel("One-time code <b>fixture</b>");
            await answer.waitFor();
            assert.equal(await answer.getAttribute("type"), "password");
            assert.equal(await login.locator("#pass").inputValue(), "");
            assert.equal(await answer.evaluate(input => input === document.activeElement), true);
            return answer;
        }
        const firstChallenge = await startPAM();
        assert.equal(await firstChallenge.inputValue(), "");
        const cancellation = page.waitForResponse(response =>
            response.url() === base + "master/auth/continue" && response.status() === 200);
        await login.getByRole("button", { name: "Cancel" }).click();
        await cancellation;
        assert.equal(scenario.cancelled, 1);
        await login.waitFor({ state: "hidden" });

        await (await startPAM()).fill("123456");
        await login.getByRole("button", { name: "Continue" }).click();
        const echo = login.getByLabel("Enter confirmation word");
        await echo.waitFor();
        assert.equal(await echo.getAttribute("type"), "text");
        assert.equal(await echo.inputValue(), "");
        await echo.fill("yes");
        await login.getByRole("button", { name: "Continue" }).click();
        await login.waitFor({ state: "hidden" });

        await page.getByRole("button", { name: "Manage Node 1999 Commands" }).click();
        await page.locator("#cmf-cmd-node-select").selectOption("custom");
        await page.locator("#cmf-cmd-node-cmd").fill("rpt stats 1999");
        scenario.expireCommand = true;
        const confirm = () => page.once("dialog", dialog => {
            assert.match(dialog.message(), /node 1999[\s\S]+rpt stats 1999/);
            return dialog.accept();
        });
        confirm();
        await page.locator("#cmd-exec-btn").click();
        await page.getByText("Your session changed. Confirm the command again.").waitFor();
        assert.equal(scenario.restores, 2);
        assert.equal(scenario.commandAttempts, 1);
        assert.equal(scenario.commands.length, 0);
        confirm();
        await page.locator("#cmd-exec-btn").click();
        await page.getByText("Synthetic command output", { exact: true }).waitFor();
        assert.equal(scenario.commandAttempts, 2);
        assert.equal(scenario.commands.length, 1);

        scenario.unknownCommand = true;
        confirm();
        await page.locator("#cmd-exec-btn").click();
        await page.getByText("The command outcome is unknown.", { exact: true }).waitFor();
        assert.equal(scenario.commandAttempts, 3);
        assert.equal(scenario.restores, 2);
        assert.deepEqual(problems, []);
        console.log("Verified HTTPS authentication, PAM prompts, coordinated restore, and command confirmation");
    } finally {
        await context.close();
    }
}

async function checkPlugins(browser, mount) {
    const context = await browser.newContext({ viewport: { width: 900, height: 600 } });
    const problems = [];
    const before = "plugins/node-info/index.html?label=one%20two&label=two%25";
    const scenario = {
        authenticated: false, commands: [], pluginRequests: [],
        plugins: [
            { name: "info", url: before, location: "both" },
            { name: "invalid", url: "plugins/node-info/index.html?%6Eode=1999", location: "before" },
            { name: "command", url: mount + "plugins/node-command/index.html", location: "before" },
            { name: "redirect", url: "plugins/redirect.html", location: "after" },
        ],
    };
    try {
        await installRoutes(context, mount, problems, scenario);
        const page = await context.newPage();
        const base = origin + mount;
        await page.goto(base + "#2000,1999");
        const panel = page.locator("#asl-statmon-dashboard-2000");
        const beforeTitle = "Node 2000 info plugin (before)";
        const beforeFrame = panel.locator(`iframe[title="${beforeTitle}"]`);
        const info = beforeFrame.contentFrame();
        const command = panel.frameLocator('iframe[title="Node 2000 command plugin (before)"]');
        await info.getByText("Node 2000 · before slot").waitFor();
        await panel.frameLocator('iframe[title="Node 2000 info plugin (after)"]')
            .getByText("Node 2000 · after slot").waitFor();
        await command.getByRole("button", { name: "Show node status" }).waitFor();
        const expectedQuery = "?label=one%20two&label=two%25&node=2000&cmdport=16701&embedloc=before";
        assert.equal(scenario.pluginRequests.filter(url => url.search === expectedQuery).length, 1);
        assert.deepEqual(await panel.locator("iframe").evaluateAll(frames => frames.map(frame => frame.title)),
            [beforeTitle, "Node 2000 command plugin (before)", "Node 2000 info plugin (after)",
                "Node 2000 redirect plugin (after)"]);
        assert.equal(scenario.statusConnections, 1);
        assert.equal(scenario.commandAttempts, undefined);
        await panel.getByText("Node 2000 invalid plugin (before) has an invalid configuration.").waitFor();
        const redirect = panel.locator(".am3-plugin").filter({
            has: page.locator('iframe[title="Node 2000 redirect plugin (after)"]'),
        });
        await redirect.getByText("Plugin could not be loaded. Reload to try again.").waitFor();
        await redirect.getByRole("button", { name: "Reload Node 2000 redirect plugin (after)" }).click();
        await redirect.getByText("Plugin could not be loaded. Reload to try again.").waitFor();

        const frame = await (await beforeFrame.elementHandle()).contentFrame();
        const useSDK = (fn, argument) => frame.evaluate(
            async ({ source, argument }) => {
                const sdk = await import("../../js/plugin-sdk.js");
                return (0, eval)(`(${source})`)(sdk, argument);
            }, { source: fn.toString(), argument });
        assert.deepEqual(await useSDK(module => ({ context: module.getContext(), frozen: Object.isFrozen(module.getContext()) })),
            { context: { node: 2000, cmdport: 16701, embedloc: "before" }, frozen: true });
        assert.equal(await useSDK(module => module.getLoginStatus()), false);
        const invalidContexts = await useSDK(module => {
            const saved = location.href;
            const errors = [];
            for (const query of ["?node=2000&cmdport=16701", "?node=2000&node=2000&cmdport=16701&embedloc=before",
                "?node=2000%0A&cmdport=16701&embedloc=before", "?node=2000&cmdport=65536&embedloc=before"]) {
                history.replaceState(null, "", query);
                try {
                    module.getContext();
                    errors.push(false);
                } catch (error) {
                    errors.push(error instanceof TypeError);
                }
            }
            history.replaceState(null, "", saved);
            return errors;
        });
        assert.deepEqual(invalidContexts, [true, true, true, true]);
        assert.equal(scenario.restores, undefined);
        await useSDK(module => {
            const unsubscribe = module.onThemeChange(theme => { document.body.dataset.changed = theme; });
            window.stopTheme = unsubscribe;
            document.body.style.minHeight = "1800px";
            module.resize();
        });
        await page.emulateMedia({ colorScheme: "dark" });
        await info.locator('body[data-changed="dark"]').waitFor();
        await useSDK(module => {
            window.stopTheme();
            window.stopTheme();
            document.body.style.minHeight = "";
            module.resize();
        });
        await page.emulateMedia({ colorScheme: "light" });
        await info.locator('html[data-bs-theme="light"]').waitFor();
        assert.equal(await info.locator("body").getAttribute("data-changed"), "dark");
        assert.ok((await beforeFrame.boundingBox()).height <= 600);

        scenario.authenticated = true;
        scenario.denyCommand = true;
        assert.deepEqual(await useSDK(module => module.sendCommand("rpt stats 2000")),
            { ok: false, status: 403, code: "denied", message: "Denied" });
        assert.equal(scenario.commandAttempts, 1);
        scenario.denyCommand = false;
        await command.getByRole("button", { name: "Show node status" }).click();
        await command.getByText("Synthetic command output").waitFor();
        assert.deepEqual(scenario.commands, [{ node: "2000", cmd: "rpt stats 2000" }]);

        await frame.evaluate(() => { document.body.dataset.retained = "yes"; });
        for (const sample of frames) scenario.statusSocket.send(JSON.stringify(sample.payload));
        await info.locator('body[data-retained="yes"]').waitFor();
        assert.equal(scenario.pluginRequests.filter(url => url.search === expectedQuery).length, 1);
        await panel.getByRole("button", { name: `Reload ${beforeTitle}` }).click();
        await info.getByText("Node 2000 · before slot").waitFor();
        assert.equal(scenario.pluginRequests.filter(url => url.search === expectedQuery).length, 2);

        const otherNode = page.locator("#asl-statmon-dashboard-1999");
        const otherInfo = otherNode.frameLocator('iframe[title="Node 1999 info plugin (before)"]');
        await otherInfo.getByText("Node 1999 · before slot").waitFor();
        await otherInfo.locator("body").evaluate(body => { body.dataset.retained = "yes"; });
        const beforeReorder = scenario.pluginRequests.length;
        await page.evaluate(() => { location.hash = "1999,2000"; });
        await page.locator(".am3-status-panel").first().and(otherNode).waitFor();
        await otherInfo.locator('body[data-retained="yes"]').waitFor();
        assert.equal(scenario.pluginRequests.length, beforeReorder);

        await page.evaluate(() => { location.hash = "1999"; });
        await panel.waitFor({ state: "detached" });
        assert.equal(page.frames().filter(item => item.url().includes("node=2000")).length, 0);
        assert.deepEqual(problems, []);
        console.log(`Verified ordered plugins, URL validation, resize, theme, SDK authorization and teardown at ${mount}`);
    } finally {
        await context.close();
    }
}

async function main() {
    for (const page of ["index", "voter", "theme"]) {
        assert.ok(fs.existsSync(path.join(root, "web", "js", "app", `${page}.js`)),
            "Run make frontend before running the browser regression test.");
    }
    if (saveDir) fs.mkdirSync(saveDir, { recursive: true });
    const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
    try {
        await checkSecureAuthentication(browser);
        for (const mount of ["/", "/allmon3/"]) {
            await checkPlugins(browser, mount);
            for (const width of [360, 768, 1024, 1440]) {
                await checkViewport(browser, mount, width);
            }
        }
    } finally {
        await browser.close();
    }
}

main().catch(error => {
    console.error(error);
    process.exitCode = 1;
});
