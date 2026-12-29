"""Passwords, sign-in and sessions."""
import base64, hashlib, hmac, os, re, secrets, threading, time
from collections import defaultdict, deque
from dataclasses import dataclass

from sqlalchemy import text

from ..core.db import work
from . import permissions

N, R, P = 2 ** 15, 8, 3   # scrypt: about 32 MB of memory for each attempt
MIN_PASSWORD, TRIES, LOCK_MINUTES, HOURS, IDLE_MINUTES = 12, 5, 15, 10, 60
ADDRESS_TRIES, ADDRESS_MINUTES = 20, 10  # wrong passwords from one computer, for any account


class SignInError(Exception):
    """Always the same words, so nobody can learn which e-mail addresses exist."""
    def __init__(self):
        super().__init__("The e-mail or password is not correct, or the account is locked for a while.")


class TooMany(Exception):
    def __init__(self):
        super().__init__("Too many attempts. Wait a few minutes, then try again.")


class Door:
    """Slows down guessing before any account is touched, and keeps many attempts at once from using up the memory."""
    def __init__(self):
        self.wrong, self.lock, self.places = defaultdict(deque), threading.Lock(), threading.BoundedSemaphore(4)

    def check(self, address):
        with self.lock:
            old = time.monotonic() - ADDRESS_MINUTES * 60
            for a in [address] if len(self.wrong) < 5000 else list(self.wrong):
                q = self.wrong[a]
                while q and q[0] < old:
                    q.popleft()
                if not q:
                    del self.wrong[a]
            if len(self.wrong.get(address, ())) >= ADDRESS_TRIES:
                raise TooMany

    def failed(self, address):
        with self.lock:
            self.wrong[address].append(time.monotonic())

    def __enter__(self):
        if not self.places.acquire(timeout=10):
            raise TooMany

    def __exit__(self, *_):
        self.places.release()


@dataclass(frozen=True)
class Person:
    user_id: str
    org_id: str
    role: str
    name: str
    email: str
    must_change: bool = False

    def need(self, action):
        permissions.need(self.role, action)


def _scrypt(password, salt, n=N, r=R, p=P):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=256 * n * r, dklen=32)


def good_password(password, email=""):
    """Long is what matters. Only the emptiest choices are refused."""
    low, name = password.lower(), email.split("@")[0].lower()
    if len(set(low)) < 5 or low in "0123456789012345678901234567890" or (len(name) > 3 and name in low) or re.fullmatch(r"(password|passw0rd|qwerty\w*|welcome|admin\w*)[\d!@#. ]*", low):
        raise ValueError("This password is too easy to guess. Use a few unrelated words.")
    return password


def hash_password(password):
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"A password needs at least {MIN_PASSWORD} characters")
    if len(password) > 200:
        raise ValueError("This password is too long")
    salt = os.urandom(16)
    return "$".join(["scrypt", str(N), str(R), str(P), base64.b64encode(salt).decode(), base64.b64encode(_scrypt(password, salt)).decode()])


def check_password(password, stored):
    kind, n, r, p, salt, want = stored.split("$")
    return hmac.compare_digest(_scrypt(password[:200], base64.b64decode(salt), int(n), int(r), int(p)), base64.b64decode(want))


_NOBODY = hash_password(secrets.token_urlsafe(24))  # compared when the e-mail is unknown: the answer takes as long
_token = lambda t: hashlib.sha256(t.encode()).hexdigest()


def sign_in(engine, email, password, org=None):
    """Returns the secret for the browser. Only its fingerprint is stored."""
    with work(engine) as c:
        u = c.execute(text("select * from auth_lookup(:e)"), {"e": email.strip()}).mappings().first()
    good = check_password(password, u["password_hash"] if u else _NOBODY)
    ok = bool(u) and good and u["active"] and not u["locked"]
    if u:
        with work(engine, user=u["id"]) as c:
            c.execute(text("select auth_result(:u, :ok, :tries, :minutes)"), {"u": u["id"], "ok": ok, "tries": TRIES, "minutes": LOCK_MINUTES})
    if not ok:
        raise SignInError
    with work(engine, user=u["id"]) as c:
        mine = [str(r[0]) for r in c.execute(text("select org_id from membership where user_id = :u and active order by created_at, org_id"), {"u": u["id"]})]
        org = str(org) if org else (mine[0] if mine else None)
        if org not in mine:
            raise SignInError
    return open_session(engine, org, u["id"], u["password_hash"])


def open_session(engine, org, user, proved=None):
    """proved: the stored password that was just checked. If it was changed meanwhile, there is no session."""
    token = secrets.token_urlsafe(32)
    with work(engine, org, user) as c:
        if proved and not c.execute(text("select password_still(:u, :p)"), {"u": user, "p": proved}).scalar():
            raise SignInError
        c.execute(text("insert into user_session(token_hash, user_id, org_id, expires_at) values (:t, :u, :o, now() + make_interval(hours => :h))"), {"t": _token(token), "u": user, "o": org, "h": HOURS})
        c.execute(text("select audit_event('sign_in', '{}')"))
    return token


def who(engine, token):
    """The person behind a session, or None. The role is read again each time, so a change applies at once."""
    if not token:
        return None
    with work(engine) as c:
        r = c.execute(text("select * from session_lookup(:t, :m)"), {"t": _token(token), "m": IDLE_MINUTES}).mappings().first()
    return Person(str(r["user_id"]), str(r["org_id"]), r["role"], r["name"], r["email"], r["must_change"]) if r else None


def sign_out(engine, token):
    p = who(engine, token)
    if p:
        with work(engine, p.org_id, p.user_id) as c:
            c.execute(text("update user_session set ended_at = now() where token_hash = :t"), {"t": _token(token)})


def change_password(engine, person, token, current, new):
    """The current password is asked again, so an unlocked computer is not enough. Every other session of the person ends."""
    with work(engine) as c:
        u = c.execute(text("select * from auth_lookup(:e)"), {"e": person.email}).mappings().one()
    ok = check_password(current, u["password_hash"]) and not u["locked"]
    with work(engine, person.org_id, person.user_id) as c:
        c.execute(text("select auth_result(:u, :ok, :tries, :minutes)"), {"u": person.user_id, "ok": ok, "tries": TRIES, "minutes": LOCK_MINUTES})
    if not ok:
        raise SignInError
    if new == current:
        raise ValueError("The new password is the same as the old one")
    with work(engine, person.org_id, person.user_id) as c:
        c.execute(text("select password_set(:u, :h, :k)"), {"u": person.user_id, "h": hash_password(good_password(new, person.email)), "k": _token(token)})


def reset_password(engine, person, user_id, password):
    """A new first password. The person must choose their own at the next sign-in."""
    person.need("user.manage")
    if str(user_id) == person.user_id:
        raise ValueError("Change your own password with the current one")
    with work(engine, person.org_id, person.user_id) as c:
        mail = c.execute(text("select email from app_user where id = :u"), {"u": user_id}).scalar() or ""
        c.execute(text("select password_set(:u, :h, null)"), {"u": user_id, "h": hash_password(good_password(password, mail))})


def change_person(engine, person, user_id, role=None, active=None):
    """Applies at once: the person's sessions end. What they did before stays under their name."""
    person.need("user.manage")
    with work(engine, person.org_id, person.user_id) as c:
        c.execute(text("select person_change(:u, :r, :a)"), {"u": user_id, "r": role, "a": active})


def set_companies(engine, person, user_id, companies):
    """companies: None for every company, or a list. Applies to the next request, also while the person is signed in."""
    person.need("user.manage")
    with work(engine, person.org_id, person.user_id) as c:
        c.execute(text("select person_companies(:u, :a, cast(:i as uuid[]))"), {"u": user_id, "a": companies is None, "i": companies or []})


def companies(engine, person):
    """None when the person sees every company."""
    with work(engine, person.org_id, person.user_id) as c:
        got = c.execute(text("select my_companies()")).scalar()
        return None if got is None else [str(i) for i in got]


def add_user(engine, person, email, name, password, role, first=True, companies=None):
    person.need("user.manage")
    if role not in permissions.ROLES:
        raise ValueError("Unknown role")
    with work(engine, person.org_id, person.user_id) as c:
        u = c.execute(text("select user_create(:e, :n, :p, :f)"), {"e": email.strip(), "n": name.strip(), "p": hash_password(good_password(password, email)), "f": first}).scalar()
        c.execute(text("insert into membership(org_id, user_id, role) values (:o, :u, :r)"), {"o": person.org_id, "u": u, "r": role})
        if companies is not None:
            c.execute(text("select person_companies(:u, false, cast(:i as uuid[]))"), {"u": u, "i": companies})
        return str(u)
