// Pi 的护栏扩展：每次工具调用先交给服务（python3 agents.py pi-hook），按它的决定放行、拦下或改参数。
// Input:  Pi 的 tool_call 事件；环境变量 YB_PY、YB_AGENTS、YB_HOOK_LOG（服务给的）
// Output: { block, reason }；改参数时就地改 event.input。出任何错都拦（Pi 的扩展抛错也按拦下，2026-12-04 实测）
// Pos:    agents.Pi 用 -e 加载；-ne 关掉了别的扩展
import { spawnSync } from "node:child_process";

export default function (pi) {
  pi.on("tool_call", async (event, ctx) => {
    try {
      const py = process.env.YB_PY, ag = process.env.YB_AGENTS;
      if (!py || !ag) return { block: true, reason: "护栏没配好，按拦下处理" };
      const cwd = (ctx && ctx.cwd) || process.cwd();
      const r = spawnSync(py, [ag, "pi-hook"], {
        input: JSON.stringify({ tool: event.toolName, id: event.toolCallId, input: event.input, cwd }),
        encoding: "utf8", timeout: 60000, env: process.env,
      });
      if (r.status !== 0 || !r.stdout) return { block: true, reason: "护栏没跑成，按拦下处理" };
      const d = JSON.parse(r.stdout);
      if (d.block !== false) return { block: true, reason: d.reason || "护栏拦下" };
      if (d.input && typeof d.input === "object") Object.assign(event.input, d.input);
      return undefined;
    } catch (e) {
      return { block: true, reason: "护栏没跑成，按拦下处理" };
    }
  });
}
