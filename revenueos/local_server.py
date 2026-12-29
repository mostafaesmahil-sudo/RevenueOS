"""A private PostgreSQL server on this computer, for tests and for trying the program. It is deleted when it stops. The installed server is never touched."""
import os, secrets, shutil, socket, subprocess, tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace


def programs():
    found = [os.environ.get("PGBIN"), *sorted(Path("C:/Program Files/PostgreSQL").glob("*/bin"), reverse=True), *sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True)]
    if shutil.which("initdb"):
        found.append(Path(shutil.which("initdb")).parent)
    return next((Path(p) for p in found if p and (list(Path(p).glob("initdb*")))), None)


@contextmanager
def server(home):
    exe, home, secret = programs(), Path(home), secrets.token_urlsafe(16)
    (home / "pw").write_text(secret)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    quiet = dict(check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run([exe / "initdb", "-D", home / "data", "-U", "postgres", "-A", "scram-sha-256", f"--pwfile={home / 'pw'}", "-E", "UTF8", "--no-locale", "-N"], **quiet)
    subprocess.run([exe / "pg_ctl", "-D", home / "data", "-l", home / "log", "-w", "-o", f"-p {port} -h 127.0.0.1 -c fsync=off -c shared_buffers=128MB", "start"], **quiet)
    def stop():
        if (home / "data").exists():
            subprocess.run([exe / "pg_ctl", "-D", home / "data", "-m", "immediate", "-w", "stop"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            shutil.rmtree(home, ignore_errors=True)
    try:
        yield SimpleNamespace(host="127.0.0.1", port=port, password=secret, home=home, stop=stop)
    finally:
        stop()


def clear_old(prefix):
    """Removes what an earlier trial left when the computer was switched off. A trial that is still running is left alone."""
    exe = programs()
    for old in Path(tempfile.gettempdir()).glob(prefix + "*"):
        data = old / "data"
        if data.exists() and subprocess.run([exe / "pg_ctl", "-D", data, "status"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 3:
            shutil.rmtree(old, ignore_errors=True)
