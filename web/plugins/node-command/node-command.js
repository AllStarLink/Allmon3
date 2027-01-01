import { getContext, getLoginStatus, sendCommand } from "../../js/plugin-sdk.js";

const button = document.getElementById("run");
const result = document.getElementById("result");

try {
    const { node } = getContext();
    button.disabled = false;
    button.addEventListener("click", async () => {
        button.disabled = true;
        try {
            if (!await getLoginStatus()) {
                result.textContent = "Sign in to Allmon3, then try again.";
                return;
            }
            const response = await sendCommand(`rpt stats ${node}`);
            result.textContent = response.ok ? response.output : response.message;
        } finally {
            button.disabled = false;
        }
    });
} catch (error) {
    if (!(error instanceof TypeError)) throw error;
    result.textContent = "Open this example from an Allmon3 node dashboard.";
}
