/*
 * Copyright(C) @@COPYDATE@@ AllStarLink
 * Allmon3 and all components are Licensed under the AGPLv3
 * see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
 */

import { asRecord, getJSON, HTTPError, submitCommand, validCommand } from "./api.js";
import { commandCSRF, isLoggedIn, recoverCommandSession } from "./auth.js";

declare const bootstrap: {
    Modal: {
        getOrCreateInstance(element: HTMLElement): { show(relatedTarget?: HTMLElement): void; hide(): void };
    };
};

const linkActions = new Map([
    ["connect", "3"],
    ["disconnect", "1"],
    ["monitor", "2"],
    ["local-monitor", "8"],
    ["disconnect-all", "6"],
    ["3", "3"],
    ["1", "1"],
    ["2", "2"],
    ["8", "8"],
    ["6", "6"],
]);

function alertBox(message: string, style: "success" | "danger"): HTMLDivElement {
    const box = document.createElement("div");
    box.className = `alert alert-${style}`;
    box.setAttribute("role", style === "success" ? "status" : "alert");
    box.textContent = message;
    return box;
}

function openDialog(node: number, templateId: string): HTMLElement | null {
    const modal = document.getElementById("commandModal")!;
    const body = document.getElementById("command-modal-body")!;
    const title = document.getElementById("commandModalTitleBox")!;
    const close = document.getElementById("cmd-exec-close")!;
    const trigger = document.activeElement;
    modal.addEventListener("hidden.bs.modal", () => {
        modal.setAttribute("role", "dialog");
        body.replaceChildren();
        if (trigger instanceof HTMLElement && trigger.isConnected) {
            trigger.focus();
        }
    }, { once: true });
    title.textContent = `Commands for node ${node}`;
    close.classList.remove("d-none");
    if (!isLoggedIn()) {
        body.replaceChildren(alertBox("Must Logon First", "danger"));
        bootstrap.Modal.getOrCreateInstance(modal).show();
        return null;
    }
    const template = document.querySelector<HTMLTemplateElement>(`#${templateId}`)!;
    body.replaceChildren(template.content.cloneNode(true));
    modal.addEventListener("shown.bs.modal", () => body.querySelector("select")?.focus(), { once: true });
    bootstrap.Modal.getOrCreateInstance(modal).show();
    return body;
}

function checkField(field: HTMLInputElement | HTMLSelectElement): boolean {
    const valid = field.checkValidity();
    field.classList.toggle("is-valid", valid);
    field.classList.toggle("is-invalid", !valid);
    field.setAttribute("aria-invalid", String(!valid));
    if (!valid) {
        field.focus();
    }
    return valid;
}

function bindCommand(body: HTMLElement, node: number, getCommand: () => string | undefined): void {
    const form = body.querySelector<HTMLFormElement>("#command-modal-form")!;
    const output = body.querySelector<HTMLElement>("#cmd-output")!;
    const execute = form.querySelector<HTMLButtonElement>("#cmd-exec-btn")!;
    const spinner = form.querySelector<HTMLElement>("#cmd-exec-spinner")!;
    const close = document.getElementById("cmd-exec-close")!;
    let pending = false;
    form.addEventListener("submit", event => {
        event.preventDefault();
        if (pending) {
            return;
        }
        const command = getCommand();
        if (command === undefined) {
            return;
        }
        const csrf = commandCSRF();
        if (!csrf) {
            output.replaceChildren(alertBox("Must Logon First", "danger"));
            return;
        }
        if (!validCommand(command)) {
            output.replaceChildren(alertBox("Enter a command of 1 to 256 characters without control characters.", "danger"));
            return;
        }
        if (!window.confirm(`Run this command on node ${node}?\n\n${command}`)) return;
        const run = async () => {
            pending = true;
            execute.classList.add("d-none");
            spinner.classList.remove("d-none");
            close.classList.add("d-none");
            let title = "Command Error";
            let status: "success" | "danger" = "danger";
            let message = "The command outcome is unknown.";
            let signIn = false;
            try {
                message = await submitCommand(node, command, csrf);
                title = "Command Successful";
                status = "success";
            } catch (error) {
                if (error instanceof HTTPError && (error.code === "session_expired" || error.code === "csrf_invalid")) {
                    await recoverCommandSession();
                    signIn = !isLoggedIn();
                    message = signIn ? "Sign in, then confirm the command again."
                        : "Your session changed. Confirm the command again.";
                } else if (error instanceof HTTPError && error.code !== "outcome_unknown" &&
                    (error.status < 500 || error.code === "command_failed" || error.code === "unavailable")) {
                    message = "The command could not be completed.";
                    if (error.status === 403) message = "You are not allowed to run this command.";
                    if (error.code === "command_failed" && error.detail) message = error.detail;
                }
            } finally {
                pending = false;
                if (form.isConnected) {
                    const text = document.createElement("pre");
                    text.textContent = message;
                    output.replaceChildren(alertBox(title, status), text);
                    execute.classList.remove("d-none");
                    spinner.classList.add("d-none");
                    if (signIn) {
                        const signInButton = document.createElement("button");
                        signInButton.type = "button";
                        signInButton.className = "btn btn-primary";
                        signInButton.textContent = "Login";
                        signInButton.addEventListener("click", () => {
                            const modal = document.getElementById("commandModal")!;
                            modal.addEventListener("hidden.bs.modal", () => document.getElementById("am3-login")?.click(), { once: true });
                            bootstrap.Modal.getOrCreateInstance(modal).hide();
                        });
                        output.append(signInButton);
                    }
                    close.classList.remove("d-none");
                    if (document.activeElement === document.body) {
                        execute.focus();
                    }
                }
            }
        };
        void run();
    });
}

export function openLink(node: number, action: string, target = ""): void {
    const body = openDialog(node, "link-command-template");
    if (!body) {
        return;
    }
    const command = body.querySelector<HTMLSelectElement>("#cmf-link-node-cmd")!;
    const remoteNode = body.querySelector<HTMLInputElement>("#cmf-link-node-num")!;
    const permanent = body.querySelector<HTMLSelectElement>("#cmf-link-node-perm")!;
    command.value = linkActions.get(action) ?? "";
    remoteNode.value = target;
    bindCommand(body, node, () => {
        if (!checkField(command)) {
            return undefined;
        }
        let opcode = Number(command.value);
        if (opcode !== 6) {
            if (!checkField(remoteNode)) {
                return undefined;
            }
            if (permanent.value === "yes") {
                opcode += 10;
            }
        }
        return `rpt cmd ${node} ilink ${opcode} ${remoteNode.value || "0"}`;
    });
}

async function loadTemplates(node: number, target: string, select: HTMLSelectElement): Promise<void> {
    const paths = ["master/ui/custom/commands", `master/ui/custom/nodecommands/${node}`];
    const sets = await Promise.all(paths.map(path => getJSON(path).catch(() => undefined)));
    if (!select.isConnected) {
        return;
    }
    const voter = location.pathname.endsWith("/voter.html");
    const customOption = select.options[select.options.length - 1];
    for (const set of sets) {
        for (const [command, label] of Object.entries(asRecord(set) ?? {})) {
            if (typeof label !== "string" || command.startsWith("voter") !== voter) {
                continue;
            }
            const value = command.replace("'", "").replace("'", "").replaceAll("&quot;", '"')
                .replace("@", () => String(node)).replace("%", () => target || "NODE");
            select.add(new Option(label, value), customOption);
        }
    }
}

export function openCLI(node: number, target = ""): void {
    const body = openDialog(node, "cli-command-template");
    if (!body) {
        return;
    }
    const select = body.querySelector<HTMLSelectElement>("#cmf-cmd-node-select")!;
    const command = body.querySelector<HTMLInputElement>("#cmf-cmd-node-cmd")!;
    select.addEventListener("change", () => {
        command.value = select.value === "custom" ? "" : select.value;
    });
    bindCommand(body, node, () => {
        if (!checkField(select) || !checkField(command)) {
            return undefined;
        }
        return command.value;
    });
    void loadTemplates(node, target, select);
}
