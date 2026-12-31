/*
 * Copyright(C) @@COPYDATE@@ AllStarLink
 * Allmon3 and all components are Licensed under the AGPLv3
 * see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
 */

import { appURL, asRecord, getJSON } from "./api.js";
import { initAuth } from "./auth.js";

declare const bootstrap: {
    Offcanvas: {
        getInstance(element: HTMLElement): { hide(): void } | null;
    };
};

let initialized = false;
export function safeURL(value: string, base = document.baseURI): URL | null {
    if (!value.trim()) {
        return null;
    }
    try {
        const url = new URL(value, base);
        return url.protocol === "http:" || url.protocol === "https:" ? url : null;
    } catch {
        return null;
    }
}

function wireLink(anchor: HTMLAnchorElement, url: URL, target = ""): void {
    anchor.href = url.href;
    if (target) {
        anchor.target = target;
        anchor.rel = "noopener";
    }
    anchor.addEventListener("click", event => {
        if (anchor.href === location.href && (!target || target === "_self") &&
                event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
            event.preventDefault();
            location.reload();
        }
    });
}

function menuLink(label: string, value: string, fallbackTarget: string, dropdown: boolean, defaultNode = false): HTMLAnchorElement | null {
    const suffix = value.match(/_(?:blank|self|parent|top)$/);
    const path = suffix ? value.slice(0, -suffix[0].length) : value;
    const isNode = /^\d+$/.test(path);
    const nodePath = dropdown || defaultNode ? `index.html#${path}` : `#${path}`;
    const url = safeURL(isNode ? nodePath : path);
    if (!url) {
        return null;
    }
    const link = document.createElement("a");
    link.className = dropdown ? "dropdown-item" : "btn am3-nav-link";
    link.textContent = label;
    wireLink(link, url, suffix?.[0] ?? (isNode && dropdown ? "" : fallbackTarget));
    return link;
}

async function createSidebarMenu(fallbackTarget: string): Promise<void> {
    const menu = await getJSON("master/ui/custom/menu").catch(() => undefined);
    const stack = document.createElement("div");
    stack.className = "am3-nav-stack";
    if (Array.isArray(menu) && menu.length > 0) {
        for (const section of menu) {
            for (const [heading, items] of Object.entries(asRecord(section) ?? {})) {
                if (!Array.isArray(items)) {
                    continue;
                }
                const dropdown = items.some(item => asRecord(item)?.type === "menu");
                const group = document.createElement("div");
                group.className = "am3-nav-group";
                const links = document.createElement("div");
                if (dropdown) {
                    const button = document.createElement("button");
                    button.type = "button";
                    button.className = "btn am3-nav-link dropdown-toggle";
                    button.dataset.bsToggle = "dropdown";
                    button.dataset.bsDisplay = "static";
                    button.setAttribute("aria-expanded", "false");
                    button.textContent = heading;
                    links.className = "dropdown-menu";
                    group.append(button, links);
                    stack.append(group);
                }
                for (const item of items) {
                    for (const [label, value] of Object.entries(asRecord(item) ?? {})) {
                        if (label === "type" || typeof value !== "string") {
                            continue;
                        }
                        const link = menuLink(label, value, fallbackTarget, dropdown);
                        if (!link) {
                            continue;
                        }
                        if (dropdown) {
                            links.append(link);
                        } else {
                            stack.append(link);
                        }
                    }
                }
            }
        }
    } else {
        const nodes = await getJSON("master/node/listall").catch(() => undefined);
        if (Array.isArray(nodes)) {
            for (const node of nodes) {
                if (typeof node !== "number" && typeof node !== "string") {
                    continue;
                }
                const nodeNumber = String(node);
                if (!/^\d+$/.test(nodeNumber)) {
                    continue;
                }
                const link = menuLink(nodeNumber, nodeNumber, "", false, true);
                if (link) {
                    stack.append(link);
                }
            }
        }
    }
    document.getElementById("asl-node-navigation")?.replaceChildren(stack);
}

function bindNavigation(): void {
    const drawer = document.getElementById("sidebarMenu")!;
    const toggle = document.getElementById("collapse-navbar-button")!;
    drawer.addEventListener("show.bs.offcanvas", () => {
        drawer.setAttribute("aria-labelledby", "am3-drawer-title");
        toggle.setAttribute("aria-expanded", "true");
    });
    drawer.addEventListener("hidden.bs.offcanvas", () => {
        drawer.removeAttribute("aria-labelledby");
        toggle.setAttribute("aria-expanded", "false");
    });
    drawer.addEventListener("click", event => {
        const link = event.target instanceof Element ? event.target.closest<HTMLAnchorElement>("a[href]") : null;
        if (link && (!link.target || link.target === "_self") && !event.defaultPrevented &&
                event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
            bootstrap.Offcanvas.getInstance(drawer)?.hide();
        }
    });
    document.querySelector(".am3-skip")?.addEventListener("click", event => {
        event.preventDefault();
        document.getElementById("am3-main")?.focus();
    });
}

async function customizeUI(): Promise<void> {
    const config = asRecord(await getJSON("master/ui/custom/html").catch(() => undefined));
    const title = config?.HEADER_TITLE;
    const logo = config?.HEADER_LOGO;
    const home = config?.HOME_BUTTON_URL;
    const target = config?.CONFIG_MENU_SINGLE_TARGET;
    const titleBox = document.getElementById("navbar-midbar");
    if (typeof title === "string") {
        if (titleBox) {
            titleBox.textContent = title;
        }
        document.title = title;
    }
    const banner = document.querySelector<HTMLImageElement>("#header-banner-img");
    if (banner && typeof logo === "string" && logo.trim()) {
        banner.src = appURL(`img/${logo}`).href;
        if (typeof title === "string") {
            banner.alt = title;
        }
    }
    const homeLink = document.querySelector<HTMLAnchorElement>("#nav-home-button");
    const homeURL = typeof home === "string" ? safeURL(home) : null;
    if (homeLink) {
        wireLink(homeLink, homeURL ?? appURL("index.html"));
    }
    await createSidebarMenu(typeof target === "string" ? target : "");
}

export function initShell(): void {
    if (initialized) {
        return;
    }
    initialized = true;
    bindNavigation();
    initAuth();
    void customizeUI();
}
