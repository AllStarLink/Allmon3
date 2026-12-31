// Copyright(C) @@COPYDATE@@ AllStarLink. Licensed under the AGPLv3.

import { asRecord } from "./api.js";
import { openCLI, openLink } from "./commands.js";
import { attachTooltips, panelIdentity, toolbar, toolButton, toolLink } from "./panels.js";
import { nodePlugins } from "./plugins.js";
import { isLoggedIn } from "./auth.js";
import { element, type Panel } from "./streams.js";

interface Connection {
    desc: string;
    ssk: number;
    ssu: number;
    time: string;
    direction: string;
    state: string;
    mode: string;
}

interface Status {
    desc: string;
    uptime: number;
    rx: boolean;
    tx: boolean;
    txEnabled: boolean;
    keyed: boolean;
    peer: string;
    connections: Map<string, Connection>;
}

function integer(value: unknown): number | undefined {
    if (typeof value !== "number" && (typeof value !== "string" || !/^-?\d+$/.test(value))) return;
    const n = Number(value);
    if (Number.isSafeInteger(n)) return n;
}

function decode(data: unknown): Status | undefined {
    const node = asRecord(data);
    if (!node || typeof node.DESC !== "string" || typeof node.UPTIME !== "number"
        || !Number.isSafeInteger(node.UPTIME) || typeof node.RXKEYED !== "boolean"
        || typeof node.TXKEYED !== "boolean" || typeof node.TXEKEYED !== "boolean"
        || typeof node.CONNKEYED !== "boolean") return;
    const peer = node.CONNKEYEDNODE;
    if (typeof peer !== "string" && peer !== false) return;

    const rawConnections = asRecord(node.CONNS);
    if (!rawConnections) return;

    const connections = new Map<string, Connection>();
    for (const [id, value] of Object.entries(rawConnections)) {
        const link = asRecord(value);
        if (!link) return;
        const ssk = integer(link.SSK);
        const ssu = integer(link.SSU);
        if (ssk === undefined || ssu === undefined || typeof link.DESC !== "string"
            || typeof link.CTIME !== "string" || typeof link.DIR !== "string"
            || typeof link.CSTATE !== "string" || typeof link.MODE !== "string") return;
        connections.set(id, {
            desc: link.DESC, ssk, ssu, time: link.CTIME, direction: link.DIR,
            state: link.CSTATE, mode: link.MODE,
        });
    }
    return {
        desc: node.DESC, uptime: node.UPTIME, rx: node.RXKEYED, tx: node.TXKEYED,
        txEnabled: node.TXEKEYED, keyed: node.CONNKEYED, peer: peer || "", connections,
    };
}

function hms(seconds: number, omitZeroHours = false): string {
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor(seconds / 60) % 60;
    const units = omitZeroHours && !hours ? [minutes, seconds % 60] : [hours, minutes, seconds % 60];
    return units.map((part) => String(part).padStart(2, "0")).join(":");
}

function uptime(seconds: number): string {
    if (seconds <= 0) return "SERVER TIME ERROR";
    const days = Math.floor(seconds / 86400);
    return (days > 0 ? `${days}d ` : "") + hms(seconds % 86400);
}

const transmitting = new Set<number>();

function favicon(node: number, tx: boolean) {
    if (tx) transmitting.add(node);
    else transmitting.delete(node);
    for (const link of document.head.querySelectorAll<HTMLLinkElement>("link[rel=icon],link[rel=apple-touch-icon]")) {
        link.href = link.href.replace(/(favicons\/favicon)(?:-tx)?(?=[-.])/,
            `$1${transmitting.size ? "-tx" : ""}`);
    }
}

const linkColumns = [
    ["Node", "node"],
    ["Description", "desc"],
    ["Last Recv", "lastr"],
    ["Conn Time", "d-none d-md-table-cell ctime"],
    ["Direction", "d-none d-lg-table-cell dir"],
    ["Connect State", "d-none d-lg-table-cell state"],
    ["Mode", "d-none d-md-table-cell mode"],
] as const;

function connectionsView(node: number) {
    const wrapper = element("div", "px-3 table-responsive am3-connections");
    const table = element("table", "table table-sm table-bordered table-hover");
    const head = table.createTHead();
    head.className = "table-dark";
    const titles = head.insertRow();
    const action = element("th");
    action.scope = "col";
    action.textContent = "\u00a0";
    for (const [title, css] of linkColumns) {
        const th = element("th", css, title);
        th.scope = "col";
        titles.append(th);
    }
    const body = table.createTBody();
    body.className = "table-group-divider";
    const empty = element("tr");
    const noLinks = empty.insertCell();
    noLinks.className = "am3-no-links";
    noLinks.textContent = "No Connections - Repeat Only";
    wrapper.append(table);
    let selection: string | undefined;

    function makeRow(id: string) {
        const row = element("tr");
        row.addEventListener("click", () => { selection = id; });
        const unlink = element("td");
        const button = toolButton("disconnect", `Unlink Node ${id}`, `Unlink node ${id}`,
            () => openLink(node, "disconnect", id), true);
        unlink.append(button);
        const cells = linkColumns.map(([, css], index) => {
            if (index === 0) {
                const th = element("th", css);
                th.scope = "row";
                const select = element("button", "am3-select-link", id);
                select.type = "button";
                select.setAttribute("aria-label", `Select node ${id} as a command target`);
                th.append(select);
                return th;
            }
            return element("td", css);
        });
        const peerName = element("span");
        const peerLabel = element("span", "am3-peer-label");
        const details = element("details", "am3-link-details d-lg-none");
        const summary = element("summary", "", "Link details");
        summary.setAttribute("aria-label", `Link details for ${id}`);
        const descriptions = element("dl");
        const hiddenValues = [
            ["Conn Time", "d-md-none"], ["Direction", ""], ["Connect State", ""], ["Mode", "d-md-none"],
        ].map(([title, css]) => {
            const description = element("dd", css);
            descriptions.append(element("dt", css, title), description);
            return description;
        });
        details.append(summary, descriptions);
        details.addEventListener("click", (event) => event.stopPropagation());
        cells[1].append(peerName, peerLabel, details);
        row.append(...cells);
        let disposeTooltip: (() => void) | undefined;
        return {
            row,
            update(link: Connection, keyed: boolean) {
                const css = link.state === "CONNECTING" ? "node-conn-noconn"
                    : keyed ? "node-conn-keyed" : "node-conn-nokey";
                row.className = css;
                unlink.className = css;
                const lastRecv = keyed ? "00:00:00" : link.ssk === -1 || link.ssu < 0 ? "Never" : hms(link.ssu);
                const values = [id, link.desc, lastRecv, link.time, link.direction, link.state, link.mode];
                for (const [i, cell] of hiddenValues.entries()) {
                    if (cell.textContent !== values[i + 3]) cell.textContent = values[i + 3];
                }
                for (const [i, cell] of cells.entries()) {
                    cell.className = `${linkColumns[i][1]} ${css}`;
                    if (i === 1) {
                        const indicator = link.state === "CONNECTING" ? "Connecting" : keyed ? "Receiving" : "";
                        if (peerName.textContent !== link.desc) peerName.textContent = link.desc;
                        if (peerLabel.textContent !== indicator) peerLabel.textContent = indicator;
                        peerLabel.hidden = !indicator;
                        peerLabel.classList.toggle("am3-peer-connecting", link.state === "CONNECTING");
                        peerLabel.classList.toggle("am3-peer-mode-connecting", link.mode === "Connecting");
                    } else if (i !== 0 && cell.textContent !== values[i]) cell.textContent = values[i];
                }
            },
            auth(loggedIn: boolean) {
                if (loggedIn && !unlink.parentNode) {
                    row.prepend(unlink);
                    disposeTooltip = attachTooltips(unlink);
                } else if (!loggedIn && unlink.parentNode) {
                    disposeTooltip?.();
                    disposeTooltip = undefined;
                    unlink.remove();
                }
            },
            dispose() {
                disposeTooltip?.();
                row.remove();
            },
        };
    }

    const rows = new Map<string, ReturnType<typeof makeRow>>();
    function auth() {
        const loggedIn = isLoggedIn();
        if (loggedIn && !action.parentNode) titles.prepend(action);
        else if (!loggedIn) action.remove();
        noLinks.colSpan = loggedIn ? 8 : 7;
        for (const entry of rows.values()) entry.auth(loggedIn);
    }
    document.addEventListener("allmon:authchange", auth);
    auth();

    return {
        wrapper,
        target: () => selection,
        dispose() {
            document.removeEventListener("allmon:authchange", auth);
            for (const entry of rows.values()) entry.dispose();
        },
        update(status: Status) {
            const { connections, keyed, peer } = status;
            for (const [id, entry] of rows) {
                if (!connections.has(id)) {
                    entry.dispose();
                    rows.delete(id);
                }
            }
            if (!connections.size) {
                if (!empty.parentNode) body.append(empty);
                return;
            }
            empty.remove();
            const ordered = Array.from(connections).sort(([a, one], [b, two]) => {
                if (one.ssk === -1 && two.ssk === -1) {
                    return (integer(a) ?? Number.MAX_SAFE_INTEGER) - (integer(b) ?? Number.MAX_SAFE_INTEGER);
                }
                if (one.ssk === -1) return 1;
                if (two.ssk === -1) return -1;
                return one.ssk - two.ssk;
            });
            const orderedRows = ordered.map(([id, link]) => {
                let entry = rows.get(id);
                if (!entry) {
                    entry = makeRow(id);
                    rows.set(id, entry);
                    entry.auth(isLoggedIn());
                }
                entry.update(link, keyed && id === peer);
                return entry.row;
            });

            // Reorder around the focused row so its control stays attached.
            const focused = document.activeElement?.closest("tr");
            let next: HTMLTableRowElement | null = null;
            for (let i = orderedRows.length - 1; i >= 0; i--) {
                const row = orderedRows[i];
                if (row !== focused && (row.parentNode !== body || row.nextElementSibling !== next)) {
                    body.insertBefore(row, next);
                }
                next = row;
            }
        },
    };
}

export function statusPanel(node: number, overrides: Promise<ReadonlyMap<string, string>>): Panel {
    const panel = element("section", "am3-panel am3-status-panel");
    panel.id = `asl-statmon-dashboard-${node}`;
    const pre = element("div");
    const header = element("div");
    header.id = `${panel.id}-header`;
    const line = element("div",
        "row d-flex justify-content-between flex-wrap flex-md-nowrap align-items-center py-1 px-2 mt-1 mb-1 border-bottom nodeline-header rounded align-middle");
    line.id = `node-line-header-${node}`;
    const { identity: desc, label, setHealth } = panelIdentity(node, "Loading status…");
    desc.id = `${header.id}-desc`;
    const numberBox = element("div", "col-md-auto align-middle numconns-box", "Links");
    const number = element("span", "", "0");
    number.id = `${node}-numconns`;
    numberBox.append(number);
    const timeBox = element("div", "col-md-auto align-middle uptime-box", "Uptime");
    const time = element("span", "", "0");
    time.id = `${node}-uptime`;
    timeBox.append(time);
    const { bar, group } = toolbar();
    const netmap = toolLink("bubble-chart", `Network Map ${node}`, "View ASL Node Map for this node",
        `https://stats.allstarlink.org/stats/${node}/networkMap`);
    netmap.id = `btn-bubble-${node}`;
    const links = connectionsView(node);
    group.append(
        netmap,
        toolLink("details", `Node Stats ${node}`, "View ASL Stats for this node", `https://stats.allstarlink.org/stats/${node}/`),
        toolButton("link-45", `Manage Node ${node} Links`, "Execute linking commands for this node",
            () => openLink(node, "", links.target())),
        toolButton("settings", `Manage Node ${node} Commands`, "Execute system commands for this node",
            () => openCLI(node, links.target())),
    );
    line.append(desc, numberBox, timeBox, bar);
    header.append(line);

    const tx = element("div");
    tx.id = `${panel.id}-txstat`;
    const txLine = element("div");
    const txSource = element("span", "am3-tx-source");
    const txPeer = element("span", "am3-tx-peer");
    const rxState = element("span", "am3-rx-state");
    const txTime = element("span", "am3-tx-time");
    txTime.id = `${node}-TXTime`;
    txLine.append(txSource, txPeer, txTime, rxState);
    txLine.hidden = true;
    const alert = element("div", "alert alert-warning am3-alert-error mx-3 py-0");
    alert.hidden = true;
    tx.append(alert, txLine);
    const connectionContainer = element("div");
    connectionContainer.id = `${panel.id}-conntable`;
    connectionContainer.hidden = true;
    connectionContainer.append(links.wrapper);
    const post = element("div");
    panel.append(header, pre, tx, connectionContainer, post);
    const plugins = nodePlugins(node, { before: pre, after: post });
    const disposeTooltips = attachTooltips(header);

    let latest: Status | undefined;
    let descriptionOverride: string | undefined;
    let disposed = false;
    let since: number | undefined;
    let timer: number | undefined;
    function updateDescription() {
        if (latest) label.textContent = descriptionOverride || latest.desc;
    }
    void overrides.then((values) => {
        if (disposed) return;
        descriptionOverride = values.get(String(node));
        updateDescription();
    });

    function drawTime() {
        if (since !== undefined) {
            txTime.textContent = `(${hms(Math.floor((performance.now() - since) / 1_000), true)})`;
        }
    }

    function render(status: Status) {
        latest = status;
        updateDescription();
        alert.hidden = true;
        setHealth("Live", panel);
        time.textContent = uptime(status.uptime);
        number.textContent = String(status.connections.size);
        let message = "Transmit - Idle";
        let css = "alert-success am3-alert-idle am3-no-tx";
        let running = false;
        if (status.rx && (status.tx || !status.txEnabled)) {
            css = "alert-warning am3-tx-local";
            message = "Transmit - Local Source";
            running = true;
        } else if (status.keyed && status.tx && !status.rx) {
            css = "alert-warning am3-tx-network";
            message = "Transmit - Network Source";
            running = true;
        } else if (status.tx && !status.rx && !status.keyed) {
            css = "alert-warning am3-tx-telemetry";
            message = "Transmit - Telemetry/Playback";
        } else if (!status.tx && !status.rx && !status.txEnabled && status.keyed) {
            css = "alert-warning am3-tx-playback-remote";
            message = `Transmit - Playback from Remote Node ${status.peer}`;
        }
        txLine.className = `alert mx-3 py-0 nodetxline ${css}`;
        txSource.textContent = message;
        rxState.textContent = status.rx ? "Local RX active" : "Local RX idle";
        rxState.dataset.active = String(status.rx);
        const sourcePeer = css.endsWith("am3-tx-network") && status.peer;
        txPeer.textContent = sourcePeer ? `Node ${sourcePeer}` : "";
        txPeer.hidden = !sourcePeer;
        txTime.hidden = !running;
        txLine.hidden = false;
        if (running) {
            if (since === undefined) {
                since = performance.now();
                drawTime();
                timer = window.setInterval(drawTime, 1_000);
            }
        } else {
            since = undefined;
            window.clearInterval(timer);
        }
        links.update(status);
        connectionContainer.hidden = false;
        favicon(node, running);
    }

    return {
        element: panel,
        configure: plugins.configure,
        receive(frame) {
            const members = asRecord(frame);
            if (!members) return { error: "Invalid status response." };
            if (!Object.hasOwn(members, node)) return "ignore";
            const sample = members[node];
            if (sample === "ERROR") {
                return { error: typeof members.ERROR === "string" ? members.ERROR : "Allmon3 is trying to reconnect…" };
            }
            const status = decode(sample);
            if (!status) return { error: "Invalid status response." };
            render(status);
            return "ok";
        },
        stale(message) {
            window.clearInterval(timer);
            since = undefined;
            alert.hidden = false;
            const warning = latest ? `${message} Showing last known status.` : message;
            if (alert.textContent !== warning) alert.textContent = warning;
            setHealth(latest ? "Stale" : "Unavailable", panel);
            if (!latest) label.textContent = "Unavailable Node";
            favicon(node, false);
        },
        dispose() {
            disposed = true;
            window.clearInterval(timer);
            plugins.dispose();
            links.dispose();
            disposeTooltips();
            favicon(node, false);
        },
    };
}
