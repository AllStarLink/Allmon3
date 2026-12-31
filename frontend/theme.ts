/*
 * Copyright(C) @@COPYDATE@@ AllStarLink
 * Allmon3 and all components are Licensed under the AGPLv3
 * see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
 */

// Loaded as a classic script before the stylesheets on both entry pages.
(() => {
    type Preference = "system" | "light" | "dark";
    const key = "allmon3.theme";
    const system = window.matchMedia("(prefers-color-scheme: dark)");
    let control: HTMLSelectElement | null = null;

    function normalize(value: string | null): Preference {
        return value === "light" || value === "dark" ? value : "system";
    }

    function read(): Preference {
        try {
            return normalize(window.localStorage.getItem(key));
        } catch {
            return "system";
        }
    }

    let preference = read();

    function apply(): void {
        document.documentElement.dataset.bsTheme =
            preference === "system" ? (system.matches ? "dark" : "light") : preference;
        if (control) control.value = preference;
    }

    apply();
    system.addEventListener("change", apply);
    window.addEventListener("storage", event => {
        if (event.key !== key && event.key !== null) return;
        try {
            if (event.storageArea !== window.localStorage) return;
        } catch {
            return;
        }
        preference = read();
        apply();
    });
    document.addEventListener("DOMContentLoaded", () => {
        control = document.querySelector<HTMLSelectElement>("#am3-theme");
        apply();
        control?.addEventListener("change", () => {
            if (!control) return;
            preference = normalize(control.value);
            apply();
            try {
                window.localStorage.setItem(key, preference);
            } catch {
                // Keep applying the preference in this tab when storage is unavailable.
            }
        });
    }, { once: true });
})();
