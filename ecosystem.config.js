// PM2 process manager config for the Telegram Fleet Orchestrator.
//
// Processes are launched through `uv run`, so the uv-managed virtualenv
// (fleet_manager/.venv, created by `uv sync`) is always used — no manual venv
// activation. Run `uv sync` in fleet_manager once before starting (see README).
//
//   pm2 start ecosystem.config.js     # start gateway + worker
//   pm2 logs / pm2 status / pm2 restart all / pm2 stop all
//   pm2 save                          # persist across reboots (with pm2 startup / pm2-installer)
//
// Postgres + Redis are expected up separately (docker compose up -d postgres redis).

const path = require("path");

const FLEET = path.join(__dirname, "fleet_manager");
const isWin = process.platform === "win32";

// Dependencies are managed by uv (`uv sync` creates this virtualenv from the lockfile).
// pm2 launches that venv's interpreter DIRECTLY (one level: pm2 -> python) — going
// through `uv run` / a `cmd /c` shim breaks stdout/stderr capture and clean kills on
// Windows. The env is still 100% uv-managed; only the process spawn is pm2's.
const VENV_PY = isWin
  ? path.join(FLEET, ".venv", "Scripts", "python.exe")
  : path.join(FLEET, ".venv", "bin", "python");

function uvProcess(name, pyArgs, logBase) {
  return {
    name,
    script: VENV_PY,
    args: pyArgs,
    interpreter: "none",
    cwd: FLEET,
    env: {
      PYTHONPATH: FLEET,
      PYTHONUTF8: "1",
      PYTHONUNBUFFERED: "1", // so stdout/stderr reach pm2 logs in real time
    },
    autorestart: true,
    max_restarts: 10,
    restart_delay: 5000,
    kill_timeout: 10000,
    windowsHide: true,
    time: true,
    out_file: path.join(FLEET, "logs", `${logBase}.out.log`),
    error_file: path.join(FLEET, "logs", `${logBase}.err.log`),
  };
}

module.exports = {
  apps: [
    uvProcess(
      "fleet-gateway",
      // Host port 8000 is owned by another prod app on this shared machine
      // (src.api.main); the fleet gateway uses 8010 to avoid the bind conflict.
      "-m uvicorn app.main:app --host 0.0.0.0 --port 8010",
      "gateway"
    ),
    uvProcess(
      "fleet-worker",
      "-m arq app.workers.arq_settings.WorkerSettings",
      "worker"
    ),
    // Real-time monitoring: connects the active-account shard, forwards every incoming
    // message/channel post to n8n (Feature 005). One shard process on current hardware
    // (≤75 sessions); Docker/pm2 restarts it and it reclaims its shard on startup.
    uvProcess(
      "fleet-watcher",
      "-m app.watchers.watcher_process",
      "watcher"
    ),
  ],
};
