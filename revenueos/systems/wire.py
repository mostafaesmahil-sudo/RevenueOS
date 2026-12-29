"""One line to one system. It only asks for records: nothing in this folder can change anything in the other system."""
import http.client, ipaddress, json, os, re, socket, ssl, time
from decimal import Decimal
from urllib.parse import urlsplit

LARGEST = 80_000_000  # one answer


class Trouble(ValueError):
    """said: our sentence, which the screens translate. theirs: the words of the other system."""
    def __init__(self, said, theirs=""):
        super().__init__(said)
        self.said, self.theirs = said, re.sub(r"\s+", " ", str(theirs or "")).strip()[:300]


def _bad(ip):
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if ip.is_loopback:
        return bool(os.environ.get("REVENUEOS_OUTSIDE_ONLY"))
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return True  # among them the address where cloud computers keep their own passwords
    return bool(os.environ.get("REVENUEOS_OUTSIDE_ONLY")) and not ip.is_global


def place(address):
    """(parts, port, number). The name is looked up once, checked, and that same number is used."""
    try:
        u = urlsplit(address.strip())
        port = u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        raise Trouble("Write the address as https://name") from None
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.fragment:
        raise Trouble("Write the address as https://name")
    try:
        ips = sorted({ipaddress.ip_address(x[4][0].split("%")[0]) for x in socket.getaddrinfo(u.hostname, port, type=socket.SOCK_STREAM)}, key=lambda ip: ip.version)
    except (OSError, ValueError):
        raise Trouble("This address was not found") from None
    if not ips or any(map(_bad, ips)):
        raise Trouble("This address is not allowed")
    if u.scheme != "https" and not all(ip.is_loopback for ip in ips):
        raise Trouble("The address must start with https, or the key could be read on the way")
    return u, port, str(ips[0])


def words(got):
    """The reason in an answer, wherever the system wrote it."""
    if isinstance(got, dict):
        for k in ("o:errorDetails", "error", "errors", "message", "detail", "title", "error_description"):
            if got.get(k):
                return words(got[k]) or str(got[k])
        return ""
    return words(got[0]) if isinstance(got, list) and got else got if isinstance(got, str) else ""


class Line:
    def __init__(self, address, secrets=(), timeout=120):
        self.u, self.port, self.ip = place(address)
        self.secrets, self.timeout, self.link = [s for s in secrets if s and len(s) > 3], timeout, None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.link:
            self.link.close()
        self.link = None

    def clean(self, said):
        for s in self.secrets:
            said = str(said).replace(s, "***")
        return said

    def _open(self):
        self.link = http.client.HTTPSConnection(self.u.hostname, self.port, timeout=self.timeout, context=ssl.create_default_context()) if self.u.scheme == "https" else http.client.HTTPConnection(self.u.hostname, self.port, timeout=self.timeout)
        self.link._create_connection = lambda to, *a, **k: socket.create_connection((self.ip, self.port), *a, **k)

    def ask(self, method, path, body=None, headers=None):
        """The answer as read, with every amount exact. headers may be a function, for a system that wants a new signature each time."""
        if isinstance(body, (dict, list)):
            body, kind = json.dumps(body, ensure_ascii=False).encode(), "application/json"
        else:
            kind = "application/x-www-form-urlencoded"
        for turn in range(4):
            h = {"Accept": "application/json", "User-Agent": "RevenueOS", **({"Content-Type": kind} if body is not None else {}), **((headers() if callable(headers) else headers) or {})}
            old = self.link is not None
            try:
                if not old:
                    self._open()
                self.link.request(method, path, body, h)
                r = self.link.getresponse()  # another address in the answer is not followed: the key would go there too
                data = r.read(LARGEST + 1)
            except ssl.SSLCertVerificationError:
                self.close()
                raise Trouble("The certificate of this address is not valid") from None
            except (OSError, http.client.HTTPException):
                self.close()
                if old and turn < 3:  # a line that was left open too long
                    continue
                raise Trouble("The system did not answer. Check the address and try again") from None
            if len(data) > LARGEST:
                self.close()
                raise Trouble("One answer of the system is too large. Choose fewer days")
            if r.status in (429, 503) and turn < 3:  # busy: it says how long to wait
                wait = r.headers.get("Retry-After", "")
                time.sleep(min(int(wait), 30) if wait.isdigit() else 2 * (turn + 1))
                continue
            break
        try:
            got = json.loads(data, parse_float=Decimal) if data else None
        except (ValueError, RecursionError):
            got = None
        if r.status == 200 and got is not None:
            return got
        theirs = self.clean(words(got))
        if r.status in (401, 403):
            raise Trouble("The system refused the key. It may be wrong, ended, or not allowed to read these records", theirs)
        if 300 <= r.status < 400:
            raise Trouble("This address leads to another one. Write the final address")
        if r.status == 404:
            raise Trouble("The system answers, but this path does not exist there. Check the address and the version", theirs)
        if r.status == 200:
            raise Trouble("The answer of the system could not be read. Check the address")
        raise Trouble(f"The system refused the question (answer {r.status})", theirs)
