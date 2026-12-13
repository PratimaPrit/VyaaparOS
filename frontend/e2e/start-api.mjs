import { spawn } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { setTimeout as delay } from "node:timers/promises";

export default async function startApi() {
  const root = fileURLToPath(new URL("../../", import.meta.url));
  const data = await mkdtemp(join(tmpdir(), "vyapaar-test-"));
  const python = join(
    root,
    ".venv",
    process.platform === "win32" ? "Scripts/python.exe" : "bin/python",
  );
  // Closing stdin also ends the isolated API if the test runner exits unexpectedly.
  const script = `import sys, threading, uvicorn
server = uvicorn.Server(uvicorn.Config("server.main:app", host="127.0.0.1", port=8021, log_level="warning"))
def stop_on_eof():
    sys.stdin.read()
    server.should_exit = True
threading.Thread(target=stop_on_eof, daemon=True).start()
server.run()`;
  const proc = spawn(python, ["-c", script], {
    cwd: root,
    stdio: ["pipe", "ignore", "inherit"],
    windowsHide: true,
    env: {
      ...process.env,
      DATA_DIR: data,
      AUTH_MODE: "demo",
      STORE: "sqlite",
      PLANNER_MODEL: "",
      LIVE_MODEL: "",
      AGENT_ENGINE_RESOURCE: "",
    },
  });
  const exited = new Promise((resolve) => proc.once("exit", resolve));
  const shutdown = async () => {
    proc.stdin.end();
    await exited;
    await rm(data, { recursive: true, force: true });
  };
  for (let i = 0; i < 150; i++) {
    if (proc.exitCode !== null)
      throw new Error("Test API could not start on port 8021.");
    try {
      const r = await fetch("http://127.0.0.1:8021/api/config");
      if (r.ok) return shutdown;
    } catch {}
    await delay(200);
  }
  await shutdown();
  throw new Error("Test API startup timed out.");
}
