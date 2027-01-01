// Copyright(C) 2023-2026 AllStarLink. Licensed under the AGPLv3.

import { appURL, asRecord, getJSON, HTTPError } from "./api.js";

export function element<K extends keyof HTMLElementTagNameMap>(
    tag: K, className = "", text = "",
): HTMLElementTagNameMap[K] {
    const el = document.createElement(tag);
    el.className = className;
    el.textContent = text;
    return el;
}

export function placeBefore(parent: HTMLElement, child: Element, next: Element | null): void {
    // BOOKWORM_COMPAT (Debian 12): remove the local type assertion once the
    // minimum compiler supports property narrowing. Keep the browser fallback.
    const container = parent as HTMLElement & { moveBefore?: (node: Node, before: Node | null) => void };
    if (child.parentNode === parent && typeof container.moveBefore === "function") {
        container.moveBefore(child, next);
    } else {
        parent.insertBefore(child, next);
    }
}

function nodeNumber(value: unknown): number | undefined {
    if (typeof value !== "number" && (typeof value !== "string" || !/^\d+$/.test(value))) {
        return;
    }
    const number = Number(value);
    if (Number.isSafeInteger(number) && number > 0) return number;
}

export interface Panel {
    element: HTMLElement;
    configure(config: Record<string, unknown>): void;
    receive(frame: unknown): "ok" | "ignore" | { error: string; incompatible?: boolean; valid?: boolean };
    stale(message: string): void;
    dispose?(): void;
}

interface Member {
    panel: Panel;
    abort: AbortController;
    detach?: () => void;
    timer?: number;
    failures: number;
}

interface Subscriber {
    receive(frame: unknown): void;
    lost(incompatible: boolean): void;
}

interface Channel {
    socket: WebSocket;
    subscribers: Set<Subscriber>;
}

interface MonitorOptions {
    area: HTMLElement;
    mode: "config" | "voter";
    create(node: number): Panel;
}

export function monitor({ area, mode, create }: MonitorOptions): void {
    const members = new Map<number, Member>();
    const channels = new Map<string, Channel>();
    const notice = element("div", "alert alert-warning mx-3");
    notice.hidden = true;
    area.append(notice);
    let active = false;
    let selection: AbortController | undefined;

    function subscribe(port: number, subscriber: Subscriber): () => void {
        const url = appURL(`ws/${port}`);
        url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
        const protocol = mode === "voter" ? "allmon3.voter.v1" : undefined;
        const key = url.href;
        let channel = channels.get(key);
        if (!channel) {
            const socket = new WebSocket(url, protocol);
            const subscribers = new Set<Subscriber>();
            channel = { socket, subscribers };
            channels.set(key, channel);
            function receive(event: MessageEvent<unknown>) {
                if (protocol && socket.protocol !== protocol) return;
                let frame: unknown;
                try {
                    frame = typeof event.data === "string" && (mode !== "voter" || event.data.length <= 1_000_000)
                        ? JSON.parse(event.data) : undefined;
                } catch {
                    frame = undefined;
                }
                for (const listener of subscribers) listener.receive(frame);
            }
            let incompatible = false;
            function open() {
                if (protocol && socket.protocol !== protocol) {
                    incompatible = true;
                    socket.close();
                }
            }
            function close() {
                if (channels.get(key)?.socket === socket) channels.delete(key);
                socket.removeEventListener("message", receive);
                socket.removeEventListener("open", open);
                socket.removeEventListener("close", close);
                for (const listener of subscribers) listener.lost(incompatible);
                subscribers.clear();
            }
            socket.addEventListener("open", open);
            socket.addEventListener("message", receive);
            socket.addEventListener("close", close);
        }
        const { socket, subscribers } = channel;
        subscribers.add(subscriber);
        return () => {
            subscribers.delete(subscriber);
            if (!subscribers.size && channels.get(key)?.socket === socket) {
                channels.delete(key);
                socket.close();
            }
        };
    }

    function retry(node: number, member: Member, message: string) {
        window.clearTimeout(member.timer);
        member.detach?.();
        member.detach = undefined;
        member.panel.stale(message);
        const maxDelay = Math.min(30, 2 ** member.failures++);
        member.timer = window.setTimeout(() => {
            void discover(node, member);
        }, 500 * maxDelay * (1 + Math.random()));
    }

    const upgrade = "Incompatible voter protocol. Upgrade the Allmon3 server and web assets together, then reload.";

    function stop(member: Member, message: string) {
        window.clearTimeout(member.timer);
        member.detach?.();
        member.detach = undefined;
        member.panel.stale(message);
    }

    async function discover(node: number, member: Member) {
        const { signal } = member.abort;
        try {
            const config = asRecord(await getJSON(`master/node/${node}/${mode}`, signal));
            if (signal.aborted) return;
            if (mode === "voter" && config && config.voterSchema !== 1) {
                stop(member, upgrade);
                return;
            }
            const port = config?.[mode === "voter" ? "voterport" : "statport"];
            if (!config || typeof port !== "number" || !Number.isInteger(port) || port < 1 || port > 65535) {
                member.panel.stale("The monitor configuration is unavailable.");
                return;
            }
            member.panel.configure(config);
            const poll = config.pollSeconds;
            const hasPollInterval = typeof poll === "number" && Number.isFinite(poll) && poll > 0;
            const deadline = hasPollInterval
                ? Math.min(2_147_483_647, 1_000 * Math.max(5, 3 * poll))
                : 60_000;
            function armDeadline() {
                window.clearTimeout(member.timer);
                member.timer = window.setTimeout(() => {
                    if (hasPollInterval) {
                        retry(node, member, "No recent data from the node. Reconnecting…");
                    } else {
                        // Legacy discovery leaves the configured polling interval unknown.
                        member.panel.stale("No recent data from the node.");
                    }
                }, deadline);
            }
            member.detach = subscribe(port, {
                receive(frame) {
                    const result = member.panel.receive(frame);
                    if (result === "ignore") return;
                    if (result === "ok" || result.valid) {
                        member.failures = 0;
                        armDeadline();
                    }
                    if (result === "ok") return;
                    if (result.incompatible) stop(member, upgrade);
                    else member.panel.stale(result.error);
                },
                lost(incompatible) {
                    if (incompatible) stop(member, upgrade);
                    else retry(node, member, mode === "voter"
                        ? "The voter websocket closed. Reconnecting… If this persists, check that the server and web assets support voter v1."
                        : "The websocket closed. Reconnecting…");
                },
            });
            armDeadline();
        } catch (error) {
            if (signal.aborted) return;
            const status = error instanceof HTTPError ? error.status : undefined;
            const message = "Could not retrieve monitor configuration from the API.";
            if (status === 400 || status === 403 || status === 404) member.panel.stale(message);
            else retry(node, member, message);
        }
    }

    function remove(node: number, member: Member) {
        member.abort.abort();
        window.clearTimeout(member.timer);
        member.detach?.();
        member.panel.dispose?.();
        member.panel.element.remove();
        members.delete(node);
    }

    async function reconcile() {
        selection?.abort();
        const { signal } = selection = new AbortController();
        let entries: unknown[];
        notice.hidden = true;
        if (location.hash) {
            entries = location.hash.slice(1).split(",");
        } else if (mode === "voter") {
            entries = [];
            notice.textContent = "At least one node ID must be passed as voter.html#NODE or voter.html#NODE1,NODE2.";
            notice.hidden = false;
        } else {
            try {
                const result = await getJSON("master/node/listall", signal);
                if (!Array.isArray(result)) throw new TypeError("Invalid node list");
                entries = result;
            } catch {
                if (!signal.aborted) {
                    notice.textContent = "Could not contact the Allmon3 manager. Check the Allmon3 service and webserver configuration.";
                    notice.hidden = false;
                }
                return;
            }
        }
        if (signal.aborted) return;
        const selected = new Set<number>();
        for (const entry of entries) {
            const node = nodeNumber(entry);
            if (node !== undefined) selected.add(node);
            else {
                notice.textContent = "Invalid node ID in the monitor selection.";
                notice.hidden = false;
            }
        }
        for (const [node, member] of members) {
            if (!selected.has(node)) remove(node, member);
        }
        const focused = document.activeElement;
        let previous: Element = notice;
        for (const node of selected) {
            let member = members.get(node);
            if (!member) {
                member = { panel: create(node), abort: new AbortController(), failures: 0 };
                members.set(node, member);
                void discover(node, member);
            }
            const el = member.panel.element;
            if (previous.nextElementSibling !== el) placeBefore(area, el, previous.nextElementSibling);
            previous = el;
        }
        if (focused instanceof HTMLElement && area.contains(focused) && focused !== document.activeElement) {
            focused.focus({ preventScroll: true });
        }
    }

    function show() {
        if (active) return;
        active = true;
        void reconcile();
    }
    window.addEventListener("hashchange", () => {
        if (active) void reconcile();
    });
    window.addEventListener("pageshow", show);
    window.addEventListener("pagehide", () => {
        active = false;
        selection?.abort();
        for (const [node, member] of members) remove(node, member);
    });
    show();
}
