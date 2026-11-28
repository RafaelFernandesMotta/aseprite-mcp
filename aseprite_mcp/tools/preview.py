import os
import subprocess
import sys
import tempfile
import signal
from ..core.paths import PathError, env_flag, resolve_in_root
from .. import mcp

ALLOW_PREVIEW_ENV = "ASEPRITE_MCP_ALLOW_PREVIEW"
BIND_ADDRESS = "127.0.0.1"

def _disabled() -> str | None:
    if env_flag(ALLOW_PREVIEW_ENV):
        return None
    return f"The preview server is disabled; set {ALLOW_PREVIEW_ENV}=1 to enable it"

def _pid_path(port: int) -> str:
    return os.path.join(tempfile.gettempdir(), f"aseprite_mcp_preview_{port}.pid")

def _pid_is_running(pid: int) -> bool:
    try:
        if os.name == "nt":
            result = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}"],
                check=False,
                capture_output=True,
                text=True
            )
            return str(pid) in result.stdout
        os.kill(pid, 0)
        return True
    except Exception:
        return False

async def start_preview_server(directory: str, port: int = 8000) -> str:
    """Start a simple HTTP server to preview exported sprites.

    The server listens on 127.0.0.1 only and serves a directory inside
    ASEPRITE_MCP_ROOT.

    Args:
        directory: Directory to serve
        port: Port to bind (default 8000)
    """
    err = _disabled()
    if err:
        return err
    try:
        directory = resolve_in_root(directory)
    except PathError as e:
        return f"Invalid directory: {e}"
    if not os.path.isdir(directory):
        return f"Directory {directory} not found"

    pid_file = _pid_path(port)
    if os.path.exists(pid_file):
        try:
            with open(pid_file, "r", encoding="utf-8") as f:
                pid = int(f.read().strip())
            if _pid_is_running(pid):
                return f"Preview server may already be running on port {port}"
        except Exception:
            pass
        os.remove(pid_file)

    args = [sys.executable, "-m", "http.server", str(port),
            "--bind", BIND_ADDRESS, "--directory", directory]
    popen_kwargs = {"cwd": directory, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    else:
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(args, **popen_kwargs)
    with open(pid_file, "w", encoding="utf-8") as f:
        f.write(str(proc.pid))

    return f"Preview server started: http://{BIND_ADDRESS}:{port}/"

async def stop_preview_server(port: int = 8000) -> str:
    """Stop the preview HTTP server for a given port.

    Args:
        port: Port to stop (default 8000)
    """
    err = _disabled()
    if err:
        return err
    pid_file = _pid_path(port)
    if not os.path.exists(pid_file):
        return f"No preview server PID found for port {port}"

    with open(pid_file, "r", encoding="utf-8") as f:
        pid = int(f.read().strip())

    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], check=False, capture_output=True)
        else:
            os.kill(pid, signal.SIGTERM)
    finally:
        os.remove(pid_file)

    return f"Preview server stopped on port {port}"

# The preview server opens a network port, so the tools are opt-in.
if env_flag(ALLOW_PREVIEW_ENV):
    start_preview_server = mcp.tool()(start_preview_server)
    stop_preview_server = mcp.tool()(stop_preview_server)
