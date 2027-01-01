/*
 * Copyright(C) 2023-2026 AllStarLink
 * Allmon3 and all components are Licensed under the AGPLv3
 * see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
 */

export function asRecord(value: unknown): Record<string, unknown> | undefined {
    if (value !== null && typeof value === "object" && !Array.isArray(value)) {
        return value as Record<string, unknown>;
    }
    return undefined;
}

export function appURL(path: string): URL {
    return new URL(path, new URL("../../", import.meta.url));
}

export class HTTPError extends Error {
    constructor(readonly status: number, readonly code?: string, readonly detail?: string) {
        super(`Request failed (${status})`);
    }
}

export async function requestJSON(path: string, options?: RequestInit): Promise<Record<string, unknown>> {
    const response = await fetch(appURL(path), { ...options, credentials: "same-origin", redirect: "error", mode: "same-origin" });
    if (!response.ok) {
        const body = asRecord(await response.json().catch(() => undefined));
        throw new HTTPError(
            response.status,
            typeof body?.code === "string" ? body.code : undefined,
            typeof body?.ERROR === "string" ? body.ERROR : undefined,
        );
    }
    const object = asRecord(await response.json());
    if (!object) {
        throw new Error("Invalid server response");
    }
    return object;
}

export async function getJSON(path: string, signal?: AbortSignal): Promise<unknown> {
    const response = await requestJSON(path, signal ? { signal } : undefined);
    if (Object.prototype.hasOwnProperty.call(response, "SUCCESS")) {
        return response.SUCCESS;
    }
    const message = response.ERROR ?? response.SECURITY;
    throw new Error(typeof message === "string" ? message : "Invalid server response");
}

export function postForm(path: string, body: URLSearchParams, csrf: string): Promise<Record<string, unknown>> {
    // Firefox sends Origin: null under the site's no-referrer policy.
    // Keep the origin for server validation without sending the page path.
    return requestJSON(path, {
        method: "POST", body, cache: "no-store", referrerPolicy: "strict-origin",
        headers: { "X-CSRF-Token": csrf },
    });
}

export async function checkSession(): Promise<Record<string, unknown> | undefined> {
    return asRecord((await requestJSON("master/auth/check", { cache: "no-store" })).SUCCESS);
}

export function validCommand(command: unknown): command is string {
    return typeof command === "string" && Boolean(command.trim()) &&
        [...command].length <= 256 && !/[\x00-\x1f\x7f-\x9f]/.test(command);
}

export async function submitCommand(node: number, command: string, csrf: string): Promise<string> {
    const body = new URLSearchParams({ node: String(node), cmd: command });
    const { SUCCESS } = await postForm("master/cmd", body, csrf);
    if (typeof SUCCESS !== "string") throw new Error("Invalid command response");
    return new TextDecoder("utf-8", { fatal: true })
        .decode(Uint8Array.from(atob(SUCCESS), character => character.charCodeAt(0)));
}
