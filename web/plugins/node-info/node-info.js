import { getContext } from "../../js/plugin-sdk.js";

try {
    const { node, embedloc } = getContext();
    document.getElementById("node").textContent = `Node ${node} · ${embedloc} slot`;
} catch (error) {
    if (!(error instanceof TypeError)) throw error;
}
