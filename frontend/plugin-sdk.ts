// Copyright(C) @@COPYDATE@@ AllStarLink. Licensed under the AGPLv3.

import { checkSession, HTTPError, submitCommand, validCommand } from "./api.js";
import { pluginResizeEvent, type Slot } from "./plugin-context.js";

type Theme = "light" | "dark";
type CommandResult = { ok: true; output: string } |
    { ok: false; status: number; code: string; message: string };

interface Context {
    readonly node: number;
    readonly cmdport: number;
    readonly embedloc: Slot;
}

export function getContext(): Context {
    const query = new URLSearchParams(location.search);
    const keys = ["node", "cmdport", "embedloc"] as const;
    const entries = new Map<string, string>();
    for (const [key, value] of query) {
        const name = key.toLowerCase();
        if (!keys.some(required => required === name)) continue;
        if (key !== name || entries.has(name)) throw new TypeError("Invalid plugin context");
        entries.set(name, value);
    }
    const node = entries.get("node");
    const cmdport = entries.get("cmdport");
    const embedloc = entries.get("embedloc");
    if (!node || !/^[1-9][0-9]{0,9}(?![\s\S])/.test(node) ||
        !cmdport || !/^[1-9][0-9]{0,4}(?![\s\S])/.test(cmdport) || Number(cmdport) > 65535 ||
        (embedloc !== "before" && embedloc !== "after")) throw new TypeError("Invalid plugin context");
    return Object.freeze({ node: Number(node), cmdport: Number(cmdport), embedloc });
}

export function getTheme(): Theme {
    try {
        // The frame script may run before its load event reaches the dashboard.
        const own = document.documentElement.dataset.bsTheme;
        const current = own ?? window.parent.document.documentElement.dataset.bsTheme;
        if (current === "dark") return "dark";
    } catch {
        // A standalone or cross-origin parent supplies no Allmon3 theme.
    }
    return "light";
}

export function onThemeChange(callback: (theme: Theme) => void): () => void {
    let previous = getTheme();
    const observer = new MutationObserver(() => {
        const next = getTheme();
        if (next !== previous) {
            previous = next;
            callback(next);
        }
    });
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-bs-theme"] });
    return () => observer.disconnect();
}

export function resize(): void {
    document.dispatchEvent(new Event(pluginResizeEvent));
}

export async function getLoginStatus(): Promise<boolean> {
    try {
        return (await checkSession())?.authenticated === true;
    } catch {
        return false;
    }
}

export async function sendCommand(command: string): Promise<CommandResult> {
    let node: number;
    try {
        node = getContext().node;
    } catch {
        return { ok: false, status: 0, code: "invalid_context", message: "Invalid plugin context" };
    }
    if (!validCommand(command)) {
        return { ok: false, status: 0, code: "invalid_command", message: "Invalid command" };
    }
    try {
        const session = await checkSession();
        if (!session || typeof session.authenticated !== "boolean" || typeof session.csrf !== "string" || !session.csrf) {
            return { ok: false, status: 0, code: "invalid_session", message: "Invalid login status response" };
        }
        if (!session.authenticated) {
            return { ok: false, status: 0, code: "sign_in_required", message: "Sign in to run commands" };
        }
        const output = await submitCommand(node, command, session.csrf);
        return { ok: true, output };
    } catch (error) {
        if (error instanceof HTTPError) {
            return { ok: false, status: error.status, code: error.code ?? "http_error",
                message: error.detail ?? error.message };
        }
        return { ok: false, status: 0, code: "request_failed", message: "Command request failed" };
    }
}
