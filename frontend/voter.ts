// Copyright(C) @@COPYDATE@@ AllStarLink. Licensed under the AGPLv3.

import { asRecord } from "./api.js";
import { openCLI } from "./commands.js";
import { attachTooltips, panelIdentity, toolbar, toolButton } from "./panels.js";
import { initShell } from "./shell.js";
import { element, monitor, type Panel } from "./streams.js";

interface Receiver {
    id: string;
    label: string;
    rssi: number | null;
    voted: boolean;
    mix: boolean;
    inactive: boolean;
}

function decode(frame: Record<string, unknown>, node: number) {
    const state = frame.state;
    if (frame.version !== 1 || frame.node !== node || !Array.isArray(frame.clients)) return;
    if (state !== "ok" && state !== "empty" && state !== "error" && state !== "reconnecting") return;
    if ((state === "ok") !== (frame.clients.length > 0)) return;
    const clients = new Map<string, Receiver>();
    let hasWinner = false;
    for (const value of frame.clients) {
        const entry = asRecord(value);
        if (!entry) return;
        const { id, label, rssi, voted, mix, inactive } = entry;
        if (typeof id !== "string" || !id || id.trim() !== id || clients.has(id)
            || typeof label !== "string"
            || typeof voted !== "boolean" || typeof mix !== "boolean" || typeof inactive !== "boolean"
            || (voted && hasWinner)
            || (rssi !== null && (typeof rssi !== "number" || !Number.isInteger(rssi) || rssi < 0 || rssi > 255))) return;
        hasWinner ||= voted;
        clients.set(id, { id, label, rssi, voted, mix, inactive });
    }
    return { state, clients };
}

function receiverRow() {
    const row = element("div", "am3-voter-row");
    const heading = element("div");
    const name = element("b");
    const state = element("span", "am3-peer-label");
    heading.append(name, state);
    const signal = element("div", "am3-voter-signal");
    const meter = element("div", "progress");
    meter.setAttribute("role", "meter");
    meter.setAttribute("aria-valuemin", "0");
    meter.setAttribute("aria-valuemax", "255");
    const bar = element("div", "progress-bar");
    meter.append(bar);
    const value = element("span", "am3-rssi-value");
    signal.append(meter, value);
    row.append(heading, signal);

    return {
        row,
        update(receiver: Receiver) {
            const { id, label, rssi, voted, mix, inactive } = receiver;
            const text = label || id;
            if (name.textContent !== text) name.textContent = text;
            const flags = [voted ? "Voted" : "", mix ? "Mixed" : "", inactive ? "Inactive" : ""].filter(Boolean);
            const caption = flags.join(" · ") || "Standard";
            if (state.textContent !== caption) state.textContent = caption;
            row.dataset.receiver = inactive ? "inactive" : mix ? "mixed" : voted ? "voted" : "standard";
            bar.className = `progress-bar bg-${inactive ? "danger" : mix ? "info" : voted ? "success" : "primary"}`;
            meter.hidden = rssi === null;
            const reading = rssi === null ? "Unavailable" : String(rssi);
            if (value.textContent !== reading) value.textContent = reading;
            if (rssi !== null) {
                meter.setAttribute("aria-label", `${text} RSSI`);
                meter.setAttribute("aria-valuenow", reading);
                const width = rssi === 255 ? 100 : (1000 + 35 * rssi) / 100;
                bar.style.width = `${width}%`;
            } else {
                meter.removeAttribute("aria-valuenow");
                bar.style.width = "";
            }
        },
    };
}

function voterPanel(node: number): Panel {
    const panel = element("section", "am3-panel am3-voter-panel");
    panel.id = `asl-votermon-node-${node}`;
    const header = element("div",
        "row d-flex justify-content-between flex-wrap flex-md-nowrap align-items-center py-1 px-2 mt-1 mb-1 border-bottom nodeline-header rounded");
    header.id = `node-header-${node}`;
    const { identity, label, setHealth } = panelIdentity(node, "Loading voter…");
    identity.id = `asl-votermon-${node}-header-desc`;
    const { bar, group } = toolbar(false);
    group.append(toolButton("settings", `Manage Node ${node} Commands`, "Execute system commands for this node",
        () => openCLI(node)));
    header.append(identity, bar);
    const data = element("div", "px-2");
    data.id = `asl-votermon-${node}-data`;
    const notice = element("div", "p-3 my-2 text-warning-emphasis bg-warning-subtle border border-warning-subtle rounded-3");
    notice.hidden = true;
    const snapshot = element("div", "am3-voter-snapshot");
    data.append(notice, snapshot);
    panel.append(header, data);
    const dispose = attachTooltips(header);
    const rows = new Map<string, ReturnType<typeof receiverRow>>();
    const empty = element("p", "am3-voter-update", "No voter receivers.");
    let hasSnapshot = false;

    return {
        element: panel,
        configure(config) {
            const name = typeof config.votertitle === "string" ? config.votertitle : `Voter ${node}`;
            label.textContent = name;
        },
        receive(frame) {
            const data = asRecord(frame);
            if (!data) return { error: "Invalid voter response." };
            if (Object.hasOwn(data, "version") && data.version !== 1) {
                return { error: "Incompatible voter snapshot.", incompatible: true };
            }
            const sample = decode(data, node);
            if (!sample) return { error: "Invalid voter response." };
            if (sample.state === "reconnecting") return { error: "Allmon3 is reconnecting to AMI.", valid: true };
            if (sample.state === "error") return { error: "Could not read the voter receivers.", valid: true };
            notice.hidden = true;
            setHealth("Live", panel);
            hasSnapshot = true;
            for (const [id, entry] of rows) {
                if (!sample.clients.has(id)) {
                    entry.row.remove();
                    rows.delete(id);
                }
            }
            if (sample.state === "empty") {
                if (!empty.parentNode) snapshot.append(empty);
            } else {
                empty.remove();
                let next = snapshot.firstElementChild;
                for (const [id, client] of sample.clients) {
                    let entry = rows.get(id);
                    if (!entry) {
                        entry = receiverRow();
                        rows.set(id, entry);
                    }
                    entry.update(client);
                    if (entry.row !== next) snapshot.insertBefore(entry.row, next);
                    next = entry.row.nextElementSibling;
                }
            }
            return "ok";
        },
        stale(message) {
            notice.hidden = false;
            const hasReadings = rows.size > 0;
            setHealth(hasSnapshot ? "Stale" : "Unavailable", panel);
            const warning = hasReadings ? `${message} Showing last known readings.` : message;
            if (notice.textContent !== warning) notice.textContent = warning;
        },
        dispose,
    };
}

initShell();
const area = document.getElementById("asl-votermon-area");
if (area) monitor({ area, mode: "voter", create: voterPanel });
