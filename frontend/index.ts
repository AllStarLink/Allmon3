// Copyright(C) @@COPYDATE@@ AllStarLink. Licensed under the AGPLv3.

import { asRecord, getJSON } from "./api.js";
import { initShell } from "./shell.js";
import { statusPanel } from "./status.js";
import { monitor } from "./streams.js";

initShell();
const area = document.getElementById("asl-statmon-dashboard-area");
if (area) {
    const overrides = getJSON("master/ui/custom/overrides").then((value) => {
        const descriptions = new Map<string, string>();
        for (const [node, description] of Object.entries(asRecord(value) ?? {})) {
            if (typeof description === "string") descriptions.set(node, description);
        }
        return descriptions;
    }).catch(() => new Map<string, string>());

    monitor({ area, mode: "config", create: (node) => statusPanel(node, overrides) });
}
