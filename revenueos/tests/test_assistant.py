"""The place for a person's own AI: closed by default, only totals leave, and only to an address that is allowed."""
import json, threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from revenueos import assistant
from revenueos.matching import service as matching
from revenueos.tests.test_channels import World

A, Z = date(2026, 3, 1), date(2026, 3, 31)


@pytest.fixture
def model():
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path, self.headers.get("Authorization"), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            if self.path.startswith("/away"):
                self.send_response(302); self.send_header("Location", "http://127.0.0.1:1/"); self.end_headers(); return
            b = json.dumps({"choices": [{"message": {"content": "Two deposits are open."}}]}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def log_message(self, *a):
            pass
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}", seen
    s.shutdown(); s.server_close()


def test_closed_then_local_then_any(app_db, org, tmp_path, model, monkeypatch):
    World(date(2026, 3, 12)).load(app_db, org, tmp_path)
    run = str(matching.run(app_db, org.preparer, org.entity, A, Z)["id"])
    url, seen = model
    ask = lambda address=url + "/v1", key="secret-key-1": assistant.ask(app_db, org.auditor, run, "What is open?", address, "small", key)
    assert assistant.mode(app_db, org.auditor) == "off"
    with pytest.raises(assistant.NotPossible, match="closed"):
        ask()
    assert not seen
    with pytest.raises(PermissionError):
        assistant.allow(app_db, org.reviewer, "any")
    assistant.allow(app_db, org.admin, "local")
    got = ask()
    path, key, body = seen[0]
    assert got["answer"] == "Two deposits are open." and path == "/v1/chat/completions" and key == "Bearer secret-key-1"
    sent = json.dumps(body)
    assert got["given"] in body["messages"][1]["content"] and "Sales by card" in sent
    from sqlalchemy import text
    from revenueos.core.db import work
    with work(app_db, org.auditor.org_id, org.auditor.user_id) as c:
        hide = c.execute(text("select reference from txn where reference <> '' union select name from legal_entity union select number from bank_account union select name from branch")).scalars().all()
        log = str(c.execute(text("select after from audit_log where action = 'ai_question'")).scalars().all())
    assert len(hide) > 20 and not [x for x in hide if x in got["given"]]
    assert "127.0.0.1" in log and "secret" not in log and "What is open" not in log
    with pytest.raises(assistant.NotPossible, match="302"):
        ask(url + "/away")
    monkeypatch.setattr(assistant.socket, "getaddrinfo", lambda h, p, **k: [(0, 0, 0, "", ({"outside.test": "8.8.8.8", "inside.test": "10.0.0.5", "meta.test": "169.254.169.254"}[h], p))])
    with pytest.raises(assistant.NotPossible, match="only a model on this computer"):
        ask("https://outside.test/v1")
    assistant.allow(app_db, org.admin, "any")
    for address, why in (("http://outside.test/v1", "https"), ("https://inside.test/v1", "inside the network"), ("https://meta.test/v1", "inside the network"), ("file:///c:/x", "Write the address"), ("https://a:b@outside.test/", "Write the address")):
        with pytest.raises(assistant.NotPossible, match=why):
            ask(address)
