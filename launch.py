import os, sys, time, signal, subprocess, json, shutil
from pathlib import Path

#find python script to use within .env
base = Path(__file__).resolve().parent
job = Path(sys.argv[1])
cfg = json.loads(job.read_text())
op = cfg["op"]
env = os.environ.copy()
for key in (
    "PYTHONHOME",
    "PYTHONPATH",
    "__PYVENV_LAUNCHER__",
    "PYTHONEXECUTABLE",
    "CLAUDECODE",
    "DYLD_LIBRARY_PATH",
    "DYLD_FRAMEWORK_PATH",
):
    env.pop(key, None)
venv = base / ".venv"
py = venv / "bin/python"
env["PATH"] = os.pathsep.join(
    map(
        str,
        [
            venv / "bin",
            Path.home() / ".local/bin",
            Path.home() / ".claude/local",
            "/opt/homebrew/bin",
            "/usr/local/bin",
            Path(sys.executable).parent,
            env.get("PATH", ""),
        ],
    )
)
env["PYTHONUNBUFFERED"] = "1"

#run subproccesses in MatLab
def run(cmd):
    p = subprocess.Popen(
        list(map(str, cmd)),
        env=env,
        cwd=base,
        start_new_session=True,
        stdin=subprocess.PIPE,
    )
    try:
        while p.poll() is None:
            if job.with_suffix(".stop").exists():
                raise RuntimeError("Stopped from MATLAB")
            reply = job.with_suffix(".input")
            if reply.exists():
                p.stdin.write(reply.read_bytes() + b"\n")
                p.stdin.flush()
                reply.unlink()
            time.sleep(0.2)
        if p.returncode:
            raise RuntimeError(
                "Step exited with status " + str(p.returncode) + ". See messages above."
            )
    finally:
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
                time.sleep(0.7)
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

#install requirements.txt and necessary packages
if op == "install":
    if not (3, 11) <= sys.version_info[:2] <= (3, 13):
        sys.exit("Select Python 3.11–3.13 above (3.12 recommended).")
    run([sys.executable, "-m", "venv", venv])
    run([py, "-m", "pip", "install", "-r", base / "requirements.txt"])
elif op == "installClaude":
    installer = job.with_suffix(".sh")
    run(
        [
            "/usr/bin/curl",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "-fsSL",
            "https://claude.ai/install.sh",
            "-o",
            installer,
        ]
    )
    run(["/bin/bash", installer, "stable"])
elif op == "login":
    run([cfg["claude"] or "claude", "auth", "login"])
else:
    if not py.exists():
        sys.exit("Use Install packages in Setup first.")
    run([py, base / "workflow.py", job])
