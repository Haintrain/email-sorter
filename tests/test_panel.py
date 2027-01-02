import http.client
import json
import threading
import time
import urllib.parse
from contextlib import closing

import pytest
from demo import ADDRESS, DemoBox, demo_ai, write_junk

from email_sorter import cli
from email_sorter import config as cfg
from email_sorter import panel as p
from email_sorter import stats
from email_sorter import state as st
from email_sorter.contract import INBOX, MailRefused
from email_sorter.run import run, scan, watch_opens
from email_sorter.state import State


class Browser:
    def __init__(self, server):
        self.port, self.cookie = server.server_address[1], ""
        self.host, self.panel = f"{p.HOST}:{self.port}", server.panel

    def send(self, method, path, body=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body, {"Host": self.host, "Cookie": self.cookie, **headers})
        response = conn.getresponse()
        self.headers, text = response.headers, response.read().decode()
        conn.close()
        return response.status, text

    def sign_in(self):
        path = p.address().split(p.HOST, 1)[1].partition("/")[2]
        assert self.send("GET", "/" + path)[0] == 303
        self.cookie = self.headers["Set-Cookie"].split(";")[0]
        return self.headers["Set-Cookie"]

    def get(self, path, **query):
        status, text = self.send("GET", f"/api/{path}?{urllib.parse.urlencode(query)}")
        assert status == 200, text
        return json.loads(text)

    def post(self, path, status=200, **data):
        got, text = self.send("POST", f"/api/{path}", json.dumps(data), **{"X-Email-Sorter": "1"})
        assert got == status, text
        return json.loads(text)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("EMAIL_SORTER_HOME", str(tmp_path))
    monkeypatch.setenv(cfg.PASSWORD_ENV, "pw")
    return tmp_path


@pytest.fixture
def box():
    return DemoBox(days=40)


@pytest.fixture
def stranger(home, box):
    """A browser that was not opened by the app."""
    cfg.settings_file().write_text(f'# mine\nemail = "{ADDRESS}"\n[run]\nhide = ["4 Noise"]\n', encoding="utf-8")
    server = p.Server(p.Panel(connect=lambda *_: box, ask=demo_ai), 0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    yield Browser(server)
    server.shutdown()
    server.server_close()


@pytest.fixture
def browser(stranger):
    stranger.sign_in()
    return stranger


def memory():
    return State(cfg.data_dir() / "state.db")


# --- who may come in


def test_only_a_browser_the_app_opened_gets_in(stranger):
    assert stranger.send("GET", "/api/status")[0] == 401
    assert stranger.send("POST", "/api/control", '{"action": "pause"}', **{"X-Email-Sorter": "1"})[0] == 401
    for bad in ("", "x", "99999999999.00", p.ticket(p.secret(), time.time() - 120)):
        stranger.send("GET", f"/open?ticket={bad}")
        assert not stranger.headers["Set-Cookie"]
    assert "HttpOnly" in stranger.sign_in() and "SameSite=Strict" in stranger.headers["Set-Cookie"]
    assert stranger.get("status")["email"] == ADDRESS


def test_other_websites_cannot_use_the_panel_through_the_browser(browser):
    evil = {"Origin": "https://evil.example", "X-Email-Sorter": "1"}
    assert browser.send("POST", "/api/control", '{"action": "pause"}')[0] == 403
    assert browser.send("POST", "/api/control", '{"action": "pause"}', **evil)[0] == 403
    assert browser.send("GET", "/api/status", Host="evil.example")[0] == 403
    assert not browser.get("status")["paused"]


def test_it_knows_no_other_files(browser):
    for path in ("/../config.py", "/config.toml", "/api/__init__", "/api/nudge", "/api/state"):
        assert browser.send("GET", path)[0] == 404


# --- new mail


def test_only_new_mail_is_listed_hidden_mail_too(browser, box):
    with closing(memory()) as state:
        run(box, state, cfg.load(), ask=demo_ai)
    new = browser.get("mail")
    shown = {int(m["id"]): m for m in new["emails"]}
    recent = time.time() - 14 * 86400
    assert shown.keys() == {m.msgid for m, _ in box.mails.values() if not m.seen and m.at > recent}
    noise = [m for m in shown.values() if m["importance"] == "4 Noise"]
    assert noise and not any(INBOX in box.mails[box.find(int(m["id"]))][0].labels for m in noise)
    assert all(m["link"].startswith("https://") for m in shown.values())
    browser.post("mail", id=new["emails"][0]["id"], seen=True)
    assert browser.get("mail")["total"] == new["total"] - 1


def test_changing_an_email(browser, box):
    uid = max(box.mails)
    meta = box.mails[uid][0]
    browser.post("mail", id=str(meta.msgid), type="Jobs", importance="2 Worth reading", seen=True)
    now = browser.post("mail", id=str(meta.msgid), importance="3 Low")
    assert (now["type"], now["importance"], now["seen"]) == ("Jobs", "3 Low", True)
    assert {"Type/Jobs", "Priority/3 Low"} == {label for label in meta.labels if "/" in label}
    state = memory()
    assert state.set_by_user(meta.msgid) and state.corrections()[0]["importance"] == "3 Low"
    state.close()
    assert "lists" in browser.post("mail", 400, id=str(meta.msgid), type="Nonsense")["error"]
    browser.post("mail", 404, id="5", seen=True)


# --- settings


def test_saving_the_lists_renames_labels_and_keeps_the_rest_of_the_file(browser, box):
    box.labels |= {"Type/Jobs", "Priority/4 Noise"}
    state = memory()
    state.record_sorted(1, "a@b.example", "S", "Jobs", "4 Noise")
    now = browser.get("sorting")
    rows = {key: [{**row, "was": row["name"]} for row in now[key]] for key in ("types", "importance")}
    rows["types"][1]["name"], rows["types"][0]["meaning"] = "Arbeit & Café", 'a "quoted" [thing] # here'
    browser.post("sorting", **rows, hide=["3 Low"], about_me="I like\nplants", rules=" one \n\n two ")
    config = cfg.load()
    assert list(config.categories.types)[:3] == ["Personal", "Arbeit & Café", "Money"] and config.hidden == {"3 Low"}
    assert config.categories.types["Personal"] == 'a "quoted" [thing] # here'
    assert "Type/Arbeit & Café" in box.labels and "Type/Jobs" not in box.labels
    assert state.verdict(1)["type"] == "Arbeit & Café"
    assert state.take("unhide") and state.take("tidy") and not state.take("tidy")
    assert cfg.preferences() == "one\ntwo" and "# mine" in cfg.read_settings()
    state.close()


def test_a_mistake_in_the_lists_changes_nothing(browser, box):
    before = cfg.read_settings()
    now = browser.get("sorting")
    rows = {key: [{**row, "was": row["name"]} for row in now[key]] for key in ("types", "importance")}
    same = {"about_me": "", "rules": "", "hide": []}
    box.labels |= {"Type/Jobs", "Type/Taken"}
    browser.post("sorting", 400, **{**rows, "types": rows["types"][:1]}, **same)
    browser.post("sorting", 400, **{**rows, "types": [*rows["types"], {"name": "", "meaning": ""}]}, **same)
    rows["types"][1]["name"] = "Taken"
    assert "already has a label" in browser.post("sorting", 400, **rows, **same)["error"]
    assert "cannot be hidden" in browser.post("sorting", 400, **{**rows, "types": now["types"]}, **{**same, "hide": ["1 Act now"]})["error"]
    assert cfg.read_settings() == before and "Type/Jobs" in box.labels


def test_options(browser):
    chosen = {"on_arrival": False, "daily_tokens": 5000, "read_clears_urgent": False, "unsubscribe": "off"}
    assert browser.post("options", **chosen) == chosen
    browser.post("options", 400, **{**chosen, "daily_tokens": -1})
    config = cfg.load()
    assert not config.watch.on_arrival and config.run.hide == ["4 Noise"]


def test_setup_from_nothing_waits_for_the_user_to_start(browser, monkeypatch):
    cfg.settings_file().unlink()
    saved = {}
    monkeypatch.setattr(cfg, "set_password", lambda email, password: saved.update({email: password}))
    assert not browser.get("status")["ready"]
    browser.post("gmail", 400, email="nonsense", password="x")
    browser.post("gmail", email=ADDRESS, password="abcd efgh")
    status = browser.get("status")
    assert saved == {ADDRESS: "abcdefgh"} and status["ready"] and status["paused"]
    assert browser.post("ai", backend="ollama", model="small", base_url="", key="")["importance"]
    assert cfg.load().ai.model == "small" and cfg.load().ai.batch_size == 5
    browser.post("ai", 400, backend="endpoint", model="m", base_url="http://public.example/v1", key="k")
    preview = browser.get("preview")
    assert len(preview["emails"]) == p.PREVIEW and preview["emails"][0]["type"]
    browser.post("control", action="resume")
    assert not browser.get("status")["paused"]


def test_unsubscribing(browser, monkeypatch):
    state = memory()
    for address in ("a@x.example", "b@x.example"):
        state.set_sender(address, st.SUGGESTED, name="X", received=9)
    monkeypatch.setattr(p, "unsubscribe_from", lambda box, s, c, a: s.set_sender(a, st.UNSUBSCRIBED, detail="ok"))
    assert browser.post("senders", address="a@x.example", action="unsubscribe")["status"] == "unsubscribed"
    browser.post("senders", address="b@x.example", action="keep")
    browser.post("senders", 400, address="x in:anywhere", action="unsubscribe")
    now = browser.get("senders")
    assert not now["suggested"] and len(now["unsubscribed"]) == len(now["keep"]) == 1
    state.close()


# --- statistics


def test_opening_times(home, box):
    state, start = State(":memory:"), time.time()
    watch_opens(box, state, start, 60)
    newest = max(box.mails)
    for n, sender in enumerate(["mia@family.example", "mia@family.example", "billing@power.example"], 1):
        box.mails[newest + n] = [type(box.mails[1][0])(newest + n, n, {INBOX}, False, at=start + 10), box._raw(sender, "M", "S")]
    watch_opens(box, state, start + 60, 60)
    box.mails[newest + 1][0].seen = box.mails[newest + 2][0].seen = True
    watch_opens(box, state, start + 130, 60)
    box.mails[newest + 3][0].seen = True
    watch_opens(box, state, start + 9000, 8000)  # the PC slept, so nobody knows when this one was opened
    opening = stats._opening(state, ADDRESS, {})
    assert opening["count"] == 2 and opening["typical"] == pytest.approx(120, abs=1)
    assert [s["address"] for s in opening["fastest"]] == ["mia@family.example"]
    state.close()


def test_statistics_add_up(browser, box):
    state = memory()
    scan(box, state, 180)
    state.close()
    data = browser.get("stats")
    assert data["received"] == len(box.mails) == sum(w["received"] for w in data["weeks"]) == sum(data["hours"]) == sum(data["weekdays"])
    assert data["opened"] == sum(m.seen for m, _ in box.mails.values())
    assert data["ignored"][0]["address"] == "hello@fastfashion.example" == data["top"][0]["address"]


def test_statistics_of_an_empty_mailbox(browser):
    assert browser.get("stats")["received"] == 0


def test_old_junk_has_a_page_of_its_own(browser, home):
    assert not browser.get("status")["junk"] and browser.get("junk") == {"total": 0, "blocked": []}
    before = browser.get("stats"), browser.get("senders")
    total = write_junk(home)
    data = browser.get("junk")
    assert browser.get("status")["junk"] and data["total"] == total == sum(y["count"] for y in data["years"])
    assert data["top"][0]["name"] == "Bramble" and data["top"][0]["sites"] == ["bramble.example", "bigbramble.example"]
    assert (browser.get("stats"), browser.get("senders")) == before


# --- modules, and taking everything along


def test_a_permission_can_be_taken_back(browser, home):
    write_junk(home)
    assert browser.get("junk")["total"] and all(m["allowed"] for m in browser.get("modules")["modules"] if m["used"])
    browser.post("modules", name="junk-list", allowed=False)
    assert browser.get("junk") == {"total": 0, "blocked": ["junk-list"]} and list(home.glob("*.csv"))
    browser.post("modules", name="gmail", allowed=False)
    assert "not allowed" in browser.send("GET", "/api/mail")[1]
    browser.post("modules", 400, name="nonsense", allowed=True)


def test_using_no_ai(browser):
    browser.post("ai", backend="off")
    assert "switched off" in browser.get("status")["ai_problem"] and browser.get("ai")["backend"] == "off"
    assert browser.send("GET", "/api/preview")[0] == 400 and browser.get("mail")["total"]


def test_a_refused_sign_in_waits_for_the_user(browser, monkeypatch):
    tries = []
    monkeypatch.setattr(browser.panel.mail, "connect", lambda *_: tries.append(1) or (_ for _ in ()).throw(MailRefused("wrong password")))
    for _ in range(3):
        assert "wrong password" in browser.send("GET", "/api/mail")[1]
    assert len(tries) == 1
    browser.post("control", action="sort")
    browser.send("GET", "/api/mail")
    assert len(tries) == 2


def test_export_and_import(browser, home):
    conn = http.client.HTTPConnection("127.0.0.1", browser.port)
    conn.request("GET", "/api/export", headers={"Host": browser.host, "Cookie": browser.cookie})
    data = conn.getresponse().read()
    conn.close()
    cfg.write_settings('email = "other@x.example"\n')
    header = {"X-Email-Sorter": "1"}
    assert browser.send("POST", "/api/import", data)[0] == 403 and browser.send("POST", "/api/import", b"x", **header)[0] == 400
    assert browser.send("POST", "/api/import", data, **header)[0] == 200
    assert browser.get("status")["email"] == ADDRESS and browser.get("status")["paused"]
    browser.cookie = ""
    assert browser.send("GET", "/api/export")[0] == 401


def test_activity_and_status_show_what_was_sorted(browser, capsys):
    with closing(memory()) as state:
        for i in range(70):
            state.record_sorted(i + 1, "a@x.example", f"Subject {i + 1}", "Jobs", "3 Low")
    recent = browser.get("activity")["recent"]
    assert [row["subject"] for row in recent] == [f"Subject {i}" for i in range(70, 10, -1)]
    assert set(recent[0]) == {"msgid", "sender", "subject", "type", "importance", "at", "summary"} and recent[0]["msgid"] == "70"
    assert cli.main(["status"]) == 0 and "Emails sorted: 70\n" in capsys.readouterr().out
