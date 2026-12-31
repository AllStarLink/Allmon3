// Copyright(C) @@COPYDATE@@ AllStarLink. Licensed under the AGPLv3.

import { appURL, asRecord } from "./api.js";
import { pluginName, pluginResizeEvent, type Slot } from "./plugin-context.js";
import { element, placeBefore } from "./streams.js";

const unsafe = /[\x00-\x1f\x7f-\x9f\\]/;
const reserved = new Set(["node", "cmdport", "embedloc"]);

function decodeComponent(value: string): string {
    const decoded = decodeURIComponent(value);
    if (unsafe.test(decoded) || /%[a-f0-9]{2}/i.test(decoded)) throw new TypeError();
    return decoded;
}

function localURL(value: unknown): URL | undefined {
    if (typeof value !== "string" || value !== value.trim() || unsafe.test(value) || value.includes("#")) return;
    const [path, ...query] = value.split("?");
    if (!path || path.startsWith("//") || /^[^/]*:/.test(path)) return;
    try {
        for (const segment of path.split("/")) {
            const decoded = decodeComponent(segment);
            if (decoded.includes("/") || decoded === "." || decoded === "..") return;
        }
        for (const pair of query.join("?").split("&")) {
            const [name, ...rest] = pair.replace(/\+/g, " ").split("=");
            if (reserved.has(decodeComponent(name).toLowerCase())) return;
            decodeComponent(rest.join("="));
        }
        const base = appURL(path.startsWith("/") ? "/" : "");
        const url = new URL(value, base);
        if (url.origin === base.origin && url.pathname.startsWith(base.pathname)) return url;
    } catch {
        // A malformed definition must never reach an iframe.
    }
}

function pluginSlot(node: number, name: string, slot: Slot, url?: URL) {
    const container = element("div", "am3-plugin mx-3 my-2");
    const title = `Node ${node} ${name} plugin (${slot})`;
    const status = element("span", "small text-body-secondary me-2");
    status.setAttribute("role", "status");
    const reload = element("button", "btn btn-sm btn-outline-secondary", "Reload plugin");
    reload.type = "button";
    reload.setAttribute("aria-label", `Reload ${title}`);
    container.append(status);
    if (!url) {
        status.textContent = `${title} has an invalid configuration.`;
        return { container, dispose: () => container.remove() };
    }
    container.append(reload);
    let frame: HTMLIFrameElement | undefined;
    let endDocument: (() => void) | undefined;
    let endLoad: AbortController | undefined;
    let timer: number | undefined;

    function clear() {
        window.clearTimeout(timer);
        endDocument?.();
        endLoad?.abort();
        frame?.remove();
    }

    function load() {
        clear();
        const current = frame = element("iframe", "am3-plugin-frame d-block w-100 border-0");
        const { signal } = endLoad = new AbortController();
        status.textContent = "Loading plugin…";
        current.title = title;
        current.referrerPolicy = "no-referrer";
        current.src = url!.href;
        function failed() {
            window.clearTimeout(timer);
            status.textContent = "Plugin could not be loaded. Reload to try again.";
        }
        timer = window.setTimeout(failed, 15_000);
        current.addEventListener("error", failed, { signal });
        current.addEventListener("load", () => {
            endDocument?.();
            window.clearTimeout(timer);
            const doc = current.contentDocument;
            if (!doc?.body || doc.location?.origin !== url!.origin) {
                failed();
                return;
            }
            status.textContent = "";
            const root = doc.documentElement;
            const body = doc.body;
            const events = new AbortController();
            let nextFrame = 0;
            function measure() {
                if (nextFrame) return;
                nextFrame = requestAnimationFrame(() => {
                    nextFrame = 0;
                    const bounds = body.getBoundingClientRect();
                    const margin = parseFloat(doc?.defaultView?.getComputedStyle(body).marginBottom ?? "0") || 0;
                    const height = Math.max(bounds.top + (doc?.defaultView?.scrollY ?? 0) + Math.max(bounds.height, body.scrollHeight) + margin,
                        root.scrollHeight > root.clientHeight ? root.scrollHeight : 0);
                    const bounded = Math.max(32, Math.min(window.innerHeight, Math.ceil(height)));
                    const cssHeight = `${bounded}px`;
                    if (current.style.height !== cssHeight) current.style.height = cssHeight;
                });
            }
            function theme() {
                root.dataset.bsTheme = document.documentElement.dataset.bsTheme === "dark" ? "dark" : "light";
            }
            theme();
            const themeObserver = new MutationObserver(theme);
            themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-bs-theme"] });
            const sizeObserver = new ResizeObserver(measure);
            sizeObserver.observe(root);
            sizeObserver.observe(body);
            doc.addEventListener(pluginResizeEvent, measure, { signal: events.signal });
            window.addEventListener("resize", measure, { signal: events.signal });
            endDocument = () => {
                themeObserver.disconnect();
                sizeObserver.disconnect();
                events.abort();
                cancelAnimationFrame(nextFrame);
                endDocument = undefined;
            };
            doc.defaultView?.addEventListener("pagehide", endDocument, { once: true, signal: events.signal });
            measure();
        }, { signal });
        container.prepend(current);
    }
    reload.addEventListener("click", load);
    load();
    return {
        container,
        dispose() {
            reload.removeEventListener("click", load);
            clear();
            container.remove();
        },
    };
}

export function nodePlugins(node: number, slots: Record<Slot, HTMLElement>) {
    const mounted = new Map<string, ReturnType<typeof pluginSlot> & { href?: string }>();

    function configure(config: Record<string, unknown>) {
        const discovered = Array.isArray(config.plugins) ? config.plugins : [];
        const port = config.cmdport;
        const used = new Set<string>();
        const ordered: Record<Slot, HTMLElement[]> = { before: [], after: [] };
        for (const value of discovered) {
            const entry = asRecord(value);
            const name = entry?.name;
            const location = entry?.location;
            if (typeof name !== "string" || !pluginName.test(name) ||
                (location !== "before" && location !== "after" && location !== "both")) continue;
            if (used.has(name)) continue;
            used.add(name);
            const positions: Slot[] = location === "both" ? ["before", "after"] : [location];
            for (const slot of positions) {
                const key = `${slot}:${name}`;
                let url: URL | undefined;
                if (typeof port === "number" && Number.isInteger(port) && port >= 1 && port <= 65535) {
                    url = localURL(entry?.url);
                    if (url) {
                        // Preserve the spelling and order of existing query pairs.
                        const context = new URLSearchParams({ node: String(node), cmdport: String(port), embedloc: slot });
                        url.search += (url.search ? "&" : "?") + context.toString();
                    }
                }
                let previous = mounted.get(key);
                if (!previous || previous.href !== url?.href) {
                    previous?.dispose();
                    previous = { ...pluginSlot(node, name, slot, url), href: url?.href };
                    mounted.set(key, previous);
                }
                ordered[slot].push(previous.container);
            }
        }
        const retained = new Set([...ordered.before, ...ordered.after]);
        for (const [key, entry] of mounted) {
            if (!retained.has(entry.container)) {
                entry.dispose();
                mounted.delete(key);
            }
        }
        for (const slot of ["before", "after"] as const) {
            const parent = slots[slot];
            let next: Element | null = parent.firstElementChild;
            for (const child of ordered[slot]) {
                if (child === next) next = next.nextElementSibling;
                else placeBefore(parent, child, next);
            }
        }
    }

    return {
        configure,
        dispose() {
            for (const entry of mounted.values()) entry.dispose();
            mounted.clear();
        },
    };
}
