// Copyright(C) @@COPYDATE@@ AllStarLink. Licensed under the AGPLv3.

import { element } from "./streams.js";

interface Tooltip {
    dispose(): void;
}

function withIcon<T extends HTMLElement>(control: T, icon: string, label: string): T {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.classList.add("node-bi", "flex-shrink-0");
    svg.setAttribute("width", "16");
    svg.setAttribute("height", "16");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", label);
    const use = document.createElementNS(svg.namespaceURI, "use");
    use.setAttribute("href", `#${icon}`);
    svg.append(use);
    control.setAttribute("aria-label", label);
    control.append(svg);
    const actionLabel: Record<string, string> = {
        "bubble-chart": "Map", details: "Stats", "link-45": "Links", settings: "Commands",
    };
    if (actionLabel[icon]) {
        const caption = element("span", "am3-action-label", actionLabel[icon]);
        caption.setAttribute("aria-hidden", "true");
        control.append(caption);
    }
    return control;
}

export function toolButton(icon: string, label: string, title: string, click: () => void, row = false) {
    const button = element("button", `btn btn-sm btn-outline-secondary ${row ? "node-line-bi" : "node-bi"}`);
    button.type = "button";
    button.addEventListener("click", click);
    return decorate(button, icon, label, title);
}

export function toolLink(icon: string, label: string, title: string, href: string) {
    const link = element("a", "btn btn-sm btn-outline-secondary node-bi");
    link.href = href;
    link.target = "_blank";
    link.rel = "noopener";
    return decorate(link, icon, label, title);
}

function decorate<T extends HTMLElement>(control: T, icon: string, label: string, title: string) {
    control.dataset.bsToggle = "tooltip";
    control.dataset.bsTitle = title;
    control.dataset.bsPlacement = "bottom";
    return withIcon(control, icon, label);
}

export function attachTooltips(root: HTMLElement): () => void {
    const { bootstrap } = window as Window & {
        bootstrap?: { Tooltip: new (el: HTMLElement) => Tooltip };
    };
    if (!bootstrap) return () => {};
    const tooltips = Array.from(root.querySelectorAll<HTMLElement>('[data-bs-toggle="tooltip"]'))
        .map((trigger) => new bootstrap.Tooltip(trigger));
    return () => tooltips.forEach((tooltip) => tooltip.dispose());
}

export function toolbar(margin = true) {
    const bar = element("div", `col col-lg-2 btn-toolbar mb-2 mb-md-0${margin ? " align-middle" : ""}`);
    const group = element("div", "btn-group me-2");
    bar.append(group);
    return { bar, group };
}

export function panelIdentity(node: number, text: string) {
    const identity = element("div", "am3-panel-identity");
    const number = element("span", "am3-node-number", String(node));
    const label = element("h2", "am3-panel-name", text);
    const health = element("span", "am3-health", "Connecting");
    const announcement = element("span", "visually-hidden");
    announcement.setAttribute("role", "status");
    identity.append(number, label, health, announcement);
    return {
        identity,
        label,
        setHealth(state: "Live" | "Stale" | "Unavailable", panel: HTMLElement) {
            if (health.textContent === state) return;
            const recovering = health.textContent === "Stale" || health.textContent === "Unavailable";
            health.textContent = state;
            panel.dataset.health = state === "Live" ? "live" : "stale";
            announcement.textContent = state === "Live" && recovering
                ? `Node ${node}: live data restored.` : `Node ${node}: ${state.toLowerCase()}.`;
        },
    };
}
