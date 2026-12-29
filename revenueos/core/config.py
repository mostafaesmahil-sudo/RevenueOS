"""Where the database is. Kept outside the project folder, so a password can never be shared with the code."""
import json, os, subprocess
from pathlib import Path

FILE = Path(os.environ.get("REVENUEOS_CONFIG") or Path.home() / ".revenueos" / "connection.json")


HERE = ("127.0.0.1", "localhost", "[::1]")  # the names of this computer


class NotSetUp(RuntimeError):
    pass


PRIVATE = {}  # the trial uses its own server, whatever else is set on this computer


def url(role):
    """role: "app" for the running program, "owner" for changes to the database structure only."""
    if role in PRIVATE:
        return PRIVATE[role]
    found = os.environ.get(f"REVENUEOS_{role.upper()}_URL")
    if not found and FILE.exists():
        found = json.loads(FILE.read_text(encoding="utf-8")).get(role)
    if not found:
        raise NotSetUp("The database is not set up yet. Run: python -m revenueos setup")
    return found


def save(urls):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".part")
    tmp.touch(mode=0o600)
    if os.name == "nt":  # only the person who ran the setup may read it. The rule is set before the passwords go in.
        # by the person's own number: a file made in an administrator window belongs to all administrators, not to the person
        me = subprocess.run([Path(os.environ["SystemRoot"], "System32", "whoami.exe"), "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, check=True).stdout.strip().rsplit(",", 1)[1].strip('"')
        subprocess.run(["icacls", str(tmp), "/inheritance:r", "/grant:r", f"*{me}:F"], capture_output=True, check=True)
    tmp.write_text(json.dumps(urls), encoding="utf-8")
    os.replace(tmp, FILE)


def network():
    """(address to listen on, names it answers to, is it behind HTTPS). It never opens to a network without HTTPS by accident."""
    host, mode = os.environ.get("REVENUEOS_HOST", "127.0.0.1"), os.environ.get("REVENUEOS_NETWORK", "")
    names = tuple(n.strip().lower() for n in os.environ.get("REVENUEOS_NAMES", "").split(",") if n.strip())
    if mode not in ("", "https", "container"):
        raise NotSetUp("REVENUEOS_NETWORK can be empty, https or container")
    if mode == "https" and not names:
        raise NotSetUp("Set REVENUEOS_NAMES to the name people type in the browser")
    if not mode and (host not in ("127.0.0.1", "localhost", "::1") or names):
        raise NotSetUp("RevenueOS does not open to a network without HTTPS, because passwords could be read on the way. See docs/OPERATIONS.md")
    return host, HERE + names, mode == "https"
