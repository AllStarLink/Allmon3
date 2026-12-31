/*
 * Copyright(C) @@COPYDATE@@ AllStarLink
 * Allmon3 and all components are Licensed under the AGPLv3
 * see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
 */

// Loaded as a classic script before the stylesheets on both entry pages.
(() => {
    type Preference = "system" | "light" | "dark";
    const key = "allmon3.theme";
    const labels = { system: "System", light: "Light", dark: "Dark" };
    const system = window.matchMedia("(prefers-color-scheme: dark)");
    let control: HTMLButtonElement | null = null;
    let icon: SVGUseElement | null = null;
    let choices: HTMLButtonElement[] = [];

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
        control?.setAttribute("aria-label", `Appearance: ${labels[preference]}`);
        icon?.setAttribute("href", `img/appearance.svg#${preference}`);
        for (const choice of choices) {
            const selected = choice.dataset.themeChoice === preference;
            choice.setAttribute("aria-pressed", String(selected));
            choice.classList.toggle("active", selected);
        }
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
        control = document.querySelector<HTMLButtonElement>("#am3-theme");
        icon = control?.querySelector("use") ?? null;
        choices = Array.from(document.querySelectorAll<HTMLButtonElement>("#am3-theme-options [data-theme-choice]"));
        apply();
        for (const choice of choices) {
            choice.addEventListener("click", () => {
                preference = normalize(choice.dataset.themeChoice ?? null);
                apply();
                control?.focus();
                try {
                    window.localStorage.setItem(key, preference);
                } catch {
                    // Keep applying the preference in this tab when storage is unavailable.
                }
            });
        }
    }, { once: true });
})();
