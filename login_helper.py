"""Open the QR login page quietly and close the temporary server after login.

The taskbar widget never depends on this server: it talks to Xiaomi cloud
directly through the upstream library. This helper only exists to obtain the
credential once; both it and the dashboard it spawns run with no console
window and exit automatically as soon as a token appears in the keyring.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path


def logged_in() -> bool:
    try:
        from mi_fitness_mcp.auth import load_mi_fitness_token
        uid, token = load_mi_fitness_token()
        return bool(uid and token)
    except Exception:
        return False


def main() -> None:
    if logged_in():
        return   # already authorized; nothing to open

    pythonw = Path(sys.executable).parent / "pythonw.exe"
    if not pythonw.exists():
        pythonw = Path(sys.executable)

    server = subprocess.Popen(
        [str(pythonw), "-c",
         "from mi_fitness_mcp.main import main; main(['dashboard'])"],
        cwd=str(Path(__file__).resolve().parent),
        creationflags=subprocess.CREATE_NO_WINDOW,
    )

    # The dashboard opens the browser itself. Poll the keyring for up to
    # 3 minutes and stop the temporary server as soon as login succeeds.
    for _ in range(180):
        if logged_in():
            break
        if server.poll() is not None:
            break
        time.sleep(1)

    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()


if __name__ == "__main__":
    main()
