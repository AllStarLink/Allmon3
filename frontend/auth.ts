// Copyright(C) @@COPYDATE@@ AllStarLink. Licensed under the AGPLv3.

import { appURL, asRecord, checkSession, HTTPError, postForm } from "./api.js";

declare const bootstrap: {
    Modal: {
        getOrCreateInstance(element: HTMLElement): { show(): void; hide(): void };
    };
};

interface AuthState {
    authenticated: boolean;
    providers: unknown[];
    csrf: string;
    rememberEnabled: boolean;
    rememberDays: number;
    canRestore: boolean;
}

interface Challenge {
    id: string;
    prompt: string;
    echo: boolean;
    csrf: string;
}

const secure = location.protocol === "https:";
const lockName = appURL("master/auth/restore").href;
let state: AuthState | undefined;
let refresh: Promise<void> | undefined;
let challenge: Challenge | undefined;
let busy = false;
let loggedIn = false;

export function commandCSRF(): string | undefined {
    return state?.authenticated ? state.csrf : undefined;
}

export function isLoggedIn(): boolean {
    return commandCSRF() !== undefined;
}

function byId<T extends HTMLElement>(id: string): T {
    return document.getElementById(id) as T;
}

function message(id: string, text: string): void {
    const box = byId(id);
    box.textContent = text;
    box.hidden = !text;
}

function render(): void {
    const login = byId<HTMLButtonElement>("am3-login");
    login.hidden = isLoggedIn();
    login.disabled = !state?.providers.length;
    byId("am3-logout").hidden = !isLoggedIn();
    const remember = byId<HTMLInputElement>("am3-remember");
    const days = secure && state?.rememberEnabled ? state.rememberDays : 0;
    remember.disabled = !days;
    byId("am3-remember-row").hidden = !days;
    if (days) {
        byId("am3-remember-label").textContent = `Remember me for ${days} days`;
    } else {
        remember.checked = false;
    }
    const authenticated = isLoggedIn();
    document.body.classList.toggle("logged-in", authenticated);
    document.body.classList.toggle("logged-out", !authenticated);
    if (authenticated !== loggedIn) {
        loggedIn = authenticated;
        document.dispatchEvent(new Event("allmon:authchange"));
    }
}

function accept(value: unknown): void {
    const next = asRecord(value);
    if (!next || typeof next.authenticated !== "boolean" || typeof next.csrf !== "string" ||
        !next.csrf || !Array.isArray(next.providers)) {
        throw new Error("Invalid authentication response");
    }
    state = {
        authenticated: next.authenticated,
        providers: next.providers,
        csrf: next.csrf,
        rememberEnabled: next.rememberEnabled === true,
        rememberDays: typeof next.rememberDays === "number" ? next.rememberDays : 0,
        canRestore: next.canRestore === true,
    };
    render();
}

async function check(): Promise<void> {
    accept(await checkSession());
}

function serialized<T>(operation: () => Promise<T>): Promise<T> {
    return navigator.locks ? navigator.locks.request(lockName, operation) : operation();
}

function refreshIdentity(): Promise<void> {
    if (refresh) return refresh;
    refresh = serialized(async () => {
        await check();
        // Web Locks serializes cookie redemption between tabs. Manual login works
        // in browsers where a cross-tab lock is unavailable.
        if (secure && navigator.locks && !state?.authenticated && state?.canRestore) {
            try {
                accept((await postForm("master/auth/restore", new URLSearchParams(), state.csrf)).SUCCESS);
            } catch {
                // A failed redemption can still leave an anonymous context usable for login.
                await check();
            }
        }
    }).catch(() => {
        state = undefined;
        render();
    }).finally(() => {
        refresh = undefined;
    });
    return refresh;
}

export async function recoverCommandSession(): Promise<void> {
    state = undefined;
    render();
    await refreshIdentity();
}

function showChallenge(next?: Challenge): void {
    challenge = next;
    byId("am3-credentials").hidden = !!next;
    byId("am3-challenge").hidden = !next;
    byId<HTMLInputElement>("user").disabled = !!next;
    byId<HTMLInputElement>("pass").disabled = !!next;
    const answer = byId<HTMLInputElement>("am3-answer");
    answer.value = "";
    answer.disabled = !next;
    byId("am3-login-submit").textContent = next ? "Continue" : "Login";
    if (next) {
        byId("am3-prompt").textContent = next.prompt;
        answer.type = next.echo ? "text" : "password";
        answer.focus();
    }
}

function authError(error: unknown): string {
    if (error instanceof HTTPError) {
        if (error.status === 429) return "Too many attempts. Wait before trying again.";
        if (error.status === 401 || error.status === 403) return "Authentication failed. Try again.";
    }
    return "Authentication is unavailable. Try again.";
}

async function submitLogin(): Promise<void> {
    if (busy) return;
    busy = true;
    const submit = byId<HTMLButtonElement>("am3-login-submit");
    submit.disabled = true;
    message("am3-login-error", "");
    const pass = byId<HTMLInputElement>("pass");
    const answer = byId<HTMLInputElement>("am3-answer");
    const remember = byId<HTMLInputElement>("am3-remember");
    const pending = challenge;
    const form = pending
        ? new URLSearchParams({ challengeId: pending.id, answer: answer.value })
        : new URLSearchParams({
            user: byId<HTMLInputElement>("user").value,
            pass: pass.value,
            remember: String(!remember.disabled && remember.checked),
        });
    pass.value = "";
    answer.value = "";
    let completed = false;
    try {
        await serialized(async () => {
            if (!pending) await check();
            const csrf = pending?.csrf ?? state?.csrf;
            if (!csrf || (!pending && !state?.providers.length)) throw new Error("Unavailable");
            const { SUCCESS } = await postForm(pending ? "master/auth/continue" : "master/login", form, csrf);
            const next = asRecord(SUCCESS);
            if (typeof next?.challengeId === "string" && typeof next.prompt === "string" && typeof next.echo === "boolean") {
                showChallenge({ id: next.challengeId, prompt: next.prompt, echo: next.echo, csrf });
                return;
            }
            accept(SUCCESS);
            showChallenge();
            completed = true;
        });
    } catch (error) {
        showChallenge();
        message("am3-login-error", authError(error));
        if (!pending && error instanceof HTTPError && error.code === "csrf_invalid") await refreshIdentity();
    } finally {
        busy = false;
        submit.disabled = false;
    }
    if (completed) {
        bootstrap.Modal.getOrCreateInstance(byId("loginModal")).hide();
    }
}

async function cancel(pending: Challenge): Promise<void> {
    try {
        const form = new URLSearchParams({ challengeId: pending.id, cancel: "true" });
        accept((await postForm("master/auth/continue", form, pending.csrf)).SUCCESS);
    } catch {
        // The server also expires abandoned conversations.
    }
}

export function initAuth(): void {
    const login = byId("loginModal");
    const logout = byId("logoutModal");
    const form = byId<HTMLFormElement>("loginBox");
    for (const modal of [login, logout]) {
        modal.addEventListener("shown.bs.modal", () => modal.setAttribute("aria-labelledby", `${modal.id}Label`));
        modal.addEventListener("hidden.bs.modal", () => modal.removeAttribute("aria-labelledby"));
    }
    byId("am3-http-warning").hidden = secure;
    login.addEventListener("show.bs.modal", () => {
        message("am3-login-error", "");
        form.reset();
        showChallenge();
    });
    login.addEventListener("shown.bs.modal", () => byId("user").focus());
    login.addEventListener("hidden.bs.modal", () => {
        if (isLoggedIn()) byId("am3-logout").focus();
    });
    login.addEventListener("hide.bs.modal", event => {
        if (busy) {
            event.preventDefault();
            return;
        }
        form.reset();
        const pending = challenge;
        showChallenge();
        if (pending) void serialized(() => cancel(pending));
    });
    form.addEventListener("submit", event => {
        event.preventDefault();
        void submitLogin();
    });
    logout.addEventListener("show.bs.modal", () => message("am3-logout-error", ""));
    logout.addEventListener("hidden.bs.modal", () => {
        if (!isLoggedIn()) byId("am3-login").focus();
    });
    byId<HTMLFormElement>("logoutBox").addEventListener("submit", event => {
        event.preventDefault();
        if (busy) return;
        const all = event.submitter?.id === "am3-revoke-all";
        const csrf = commandCSRF();
        if (!csrf) return;
        busy = true;
        void serialized(async () => {
            try {
                const path = all ? "master/auth/revoke-all" : "master/auth/logout";
                accept((await postForm(path, new URLSearchParams(), csrf)).SUCCESS);
                bootstrap.Modal.getOrCreateInstance(logout).hide();
            } catch (error) {
                message("am3-logout-error", "Could not end the session.");
                if (error instanceof HTTPError && (error.status === 401 || error.code === "csrf_invalid")) {
                    state = undefined;
                    render();
                    await check().catch(() => undefined);
                }
            } finally {
                busy = false;
            }
        });
    });
    render();
    void refreshIdentity();
}
