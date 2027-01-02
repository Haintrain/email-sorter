import json
import re

import pytest

from email_sorter import run as r
from email_sorter import state as st
from email_sorter import unsubscribe as u
from email_sorter.config import Categories, Config, ConfigError, ModulesConfig, RunConfig, UnsubscribeConfig, parse
from email_sorter.contract import INBOX, Message, SenderLine
from email_sorter.modules.gmail import search_text
from email_sorter.state import State


class FakeBox:
    """A mailbox in memory that understands the searches run.py makes."""

    def __init__(self, mails, used=(), old=()):
        self.mails = {m.uid: m for m in mails}
        self.used = used
        self.old = set(old)  # uids of mail from before the last 30 days

    def search(self, query):
        query = search_text(query)
        if label := re.match(r'label:"(.+)"', query):
            return [m.uid for m in self.mails.values() if label.group(1) in m.labels]
        if query.startswith("in:sent"):
            return []
        if query.startswith("from:") and "subject:" in query:
            return [1] if query.split()[0].removeprefix("from:") in self.used else []
        if query.startswith("from:"):
            return [m.uid for m in self.mails.values() if m.sender == query.removeprefix("from:")]
        if query.startswith("in:inbox newer_than:"):
            return [uid for uid, m in self.mails.items() if INBOX in m.labels]
        if query.startswith("in:inbox older_than:"):
            return [uid for uid, m in self.mails.items() if uid in self.old and INBOX in m.labels]
        if query.startswith("newer_than:30d"):
            return [uid for uid in self.mails if uid not in self.old]
        return list(self.mails)

    def find(self, msgid):
        return next((uid for uid, m in self.mails.items() if m.msgid == msgid), None)

    def read_with_label(self, name):
        return [m.uid for m in self.mails.values() if name in m.labels and m.seen]

    def meta(self, uids):
        return [self.mails[u] for u in uids]

    messages = meta

    def sender_lines(self, uids):
        return [SenderLine(m.uid, m.sender, m.name, m.seen, bool(m.unsubscribe)) for m in self.meta(uids)]

    def archive(self, uids, label, undo=False):
        for uid in uids:
            self.mails[uid].labels ^= {label, INBOX}

    def create_labels(self, names):
        pass

    def send(self, message):
        raise AssertionError("no mail is sent in tests")

    def add_labels(self, uid, names):
        self.mails[uid].labels |= set(names)

    def remove_labels(self, uid, names):
        self.mails[uid].labels -= set(names)


def mail(uid, sender="n@shop.example", **kw):
    kw.setdefault("unsubscribe", "<https://shop.example/u>")
    return Message(uid=uid, msgid=uid + 1000, labels={INBOX}, seen=False, sender=sender, subject=f"S{uid}", authenticated=True, **kw)


def everything_is(type_, importance):
    def ask(prompt, schema):
        ids = range(prompt.count('"bulk"'))
        return json.dumps({"emails": [{"id": i, "type": type_, "importance": importance} for i in ids]})

    return ask


@pytest.fixture
def state():
    s = State(":memory:")
    yield s
    s.close()


def config(**kw):
    return Config(email="me@x.example", **kw)


def test_sorting_labels_mail_once_and_leaves_it_in_the_inbox(state):
    box = FakeBox([mail(1), mail(2)])
    r.sort_mail(box, state, config(), ask=everything_is("Promotions", "4 Noise"))
    assert box.mails[1].labels == {INBOX, "Type/Promotions", "Priority/4 Noise"}

    def not_again(*_):
        raise AssertionError("already sorted")

    r.sort_mail(box, state, config(), ask=not_again)


def test_archive_noise_only_touches_noise(state):
    box = FakeBox([mail(1)])
    r.sort_mail(box, state, config(run=RunConfig(archive_noise=True)), ask=everything_is("Social", "3 Low"))
    box.mails[2] = mail(2)
    r.sort_mail(box, state, config(run=RunConfig(archive_noise=True)), ask=everything_is("Social", "4 Noise"))
    assert INBOX in box.mails[1].labels and INBOX not in box.mails[2].labels


def test_dry_run_changes_nothing(state):
    box = FakeBox([mail(1)])
    r.run(box, state, config(), dry_run=True, ask=everything_is("Social", "3 Low"))
    assert box.mails[1].labels == {INBOX} and not state.is_sorted(1001) and state.get_meta("last_success") is None


def test_changed_labels_are_learned(state):
    box = FakeBox([mail(1)])
    r.sort_mail(box, state, config(), ask=everything_is("Promotions", "4 Noise"))
    box.mails[1].labels = {INBOX, "Type/Jobs", "Priority/1 Act now"}
    r.tidy(box, state, config())
    (fix,) = state.corrections()
    assert (fix["type"], fix["importance"]) == ("Jobs", "1 Act now")
    assert r.learn(box.meta([1]), state, Categories()) == 0


def test_urgent_is_cleared_once_read(state):
    box = FakeBox([mail(1), mail(2)])
    r.sort_mail(box, state, config(), ask=everything_is("Money", "1 Act now"))
    box.mails[1].seen = True
    r.tidy(box, state, config())
    assert box.mails[1].labels == {INBOX, "Type/Money", "Priority/2 Worth reading"}
    assert "Priority/1 Act now" in box.mails[2].labels
    r.tidy(box, state, config())
    assert state.corrections() == []  # our own change is not mistaken for the user's


def test_urgent_set_by_the_user_stays(state):
    box = FakeBox([mail(1)])
    r.sort_mail(box, state, config(), ask=everything_is("Money", "3 Low"))
    box.mails[1].labels = {INBOX, "Type/Money", "Priority/1 Act now"}
    box.mails[1].seen = True
    r.tidy(box, state, config())
    r.tidy(box, state, config())
    assert "Priority/1 Act now" in box.mails[1].labels


def test_mail_already_read_is_never_urgent(state):
    box = FakeBox([mail(1)])
    box.mails[1].seen = True
    r.sort_mail(box, state, config(), ask=everything_is("Money", "1 Act now"))
    assert "Priority/2 Worth reading" in box.mails[1].labels and "Priority/1 Act now" not in box.mails[1].labels
    box.mails[2] = mail(2)
    box.mails[2].seen = True
    r.sort_mail(box, state, config(run=RunConfig(read_clears_urgent=False)), ask=everything_is("Money", "1 Act now"))
    assert "Priority/1 Act now" in box.mails[2].labels


def test_review_mode_suggests_and_waits(state):
    box = FakeBox([mail(i) for i in range(1, 7)])
    assert r.find_unused(box, state, config()) == 1
    assert state.sender("n@shop.example")["status"] == st.SUGGESTED
    assert r.SUGGESTED in box.mails[6].labels
    assert r.find_unused(box, state, config()) == 0


def test_senders_that_stopped_writing_are_not_suggested(state):
    box = FakeBox([mail(i) for i in range(1, 7)], old=range(1, 7))
    assert r.find_unused(box, state, config()) == 0
    assert state.sender("n@shop.example") is None


def test_suggestion_is_withdrawn_when_the_sender_stops_and_returns_when_they_resume(state):
    box = FakeBox([mail(i) for i in range(1, 7)] + [mail(i, "b@other.example") for i in range(11, 17)])
    assert r.find_unused(box, state, config()) == 2
    box.old = set(range(1, 7))
    assert r.find_unused(box, state, config()) == 0
    assert state.sender("n@shop.example") is None and r.SUGGESTED not in box.mails[6].labels
    assert state.sender("b@other.example")["status"] == st.SUGGESTED and r.SUGGESTED in box.mails[16].labels
    box.mails[20] = mail(20)
    assert r.find_unused(box, state, config()) == 1


def test_services_in_use_are_left_alone(state):
    box = FakeBox([mail(i) for i in range(1, 7)], used=["shop.example"])
    assert r.find_unused(box, state, config()) == 0
    assert state.sender("n@shop.example")["status"] == st.IN_USE


def test_do_it_label_unsubscribes_and_never_label_keeps(state, monkeypatch):
    asked = []
    monkeypatch.setattr(r, "unsubscribe", lambda m, *_, **__: asked.append(m.sender) or u.Result("done", "ok"))
    box = FakeBox([mail(1), mail(2), mail(3, "keep@y.example"), mail(4, "me@x.example")])
    for uid in (1, 2, 4):
        box.mails[uid].labels |= {r.DO_IT, r.SUGGESTED}
    box.mails[3].labels.add(r.NEVER)
    r.apply_choices(box, state, config())
    assert asked == ["n@shop.example"]
    assert state.sender("n@shop.example")["status"] == st.UNSUBSCRIBED
    assert state.sender("keep@y.example")["status"] == st.KEEP
    assert all(m.labels == {INBOX} for m in box.mails.values())


def test_unsubscribing_skips_newer_mail_without_an_unsubscribe_header(state, monkeypatch):
    used = []
    monkeypatch.setattr(r, "unsubscribe", lambda m, *_, **__: used.append(m.uid) or u.Result("done", "ok"))
    box = FakeBox([mail(1), mail(2), mail(3, unsubscribe="")])
    assert r.unsubscribe_from(box, state, config(), "n@shop.example") == st.UNSUBSCRIBED
    assert used == [2]


def test_label_is_cleared_once_the_sender_is_dealt_with(state):
    box = FakeBox([mail(i) for i in range(1, 7)])
    r.find_unused(box, state, config())
    state.set_sender("n@shop.example", st.UNSUBSCRIBED)
    r.find_unused(box, state, config())
    assert r.SUGGESTED not in box.mails[6].labels


def test_archive_moves_only_old_inbox_mail_and_can_be_undone(monkeypatch):
    monkeypatch.setattr(r, "ARCHIVE_BATCH", 2)
    box = FakeBox([mail(i) for i in range(1, 7)], old=range(1, 6))
    assert r.archive_old(box, 21, dry_run=True) == 5
    assert all(m.labels == {INBOX} for m in box.mails.values())
    assert r.archive_old(box, 21) == 5
    assert [m.labels for m in box.mails.values()] == [{r.ARCHIVED}] * 5 + [{INBOX}]
    assert r.archive_old(box, 21) == 0
    assert r.archive_old(box, 21, undo=True) == 5
    assert all(m.labels == {INBOX} for m in box.mails.values())


def test_auto_mode_unsubscribes(state, monkeypatch):
    monkeypatch.setattr(r, "unsubscribe", lambda *_, **__: u.Result("done", "ok"))
    box = FakeBox([mail(i) for i in range(1, 7)])
    r.find_unused(box, state, config(unsubscribe=UnsubscribeConfig(mode="auto")))
    row = state.sender("n@shop.example")
    assert (row["status"], row["received"]) == (st.UNSUBSCRIBED, 6)


def test_runs_about_once_a_day(state):
    assert r.is_due(state, 20)
    state.set_meta("last_success", "1000000")
    assert not r.is_due(state, 20, now=1000000 + 19 * 3600)
    assert r.is_due(state, 20, now=1000000 + 21 * 3600)


def test_example_settings_match_the_defaults():
    text = open("config.example.toml", encoding="utf-8").read()
    assert parse(text) == Config(email="you@gmail.com", modules=ModulesConfig(["gmail"]))


OWN = Categories({"Work": "w", "Rest": "r"}, {"Now": "n", "Soon": "s", "Junk": "j"})


def test_own_importance_levels_keep_their_roles(state):
    box = FakeBox([mail(1), mail(2)])
    settings = config(categories=OWN, run=RunConfig(archive_noise=True))
    r.sort_mail(box, state, settings, ask=everything_is("Work", "Now"))
    box.mails[1].seen = True
    r.tidy(box, state, settings)
    assert box.mails[1].labels == {INBOX, "Type/Work", "Priority/Soon"}
    box.mails[3] = mail(3)
    r.sort_mail(box, state, settings, ask=everything_is("Rest", "Junk"))
    assert box.mails[3].labels == {"Type/Rest", "Priority/Junk"}


def test_renaming_a_category_is_not_taken_for_a_correction(state):
    box = FakeBox([mail(1)])
    r.sort_mail(box, state, config(), ask=everything_is("Jobs", "3 Low"))
    renamed = Categories({"Work": "w", "Rest": "r"})
    r.tidy(box, state, config(categories=renamed))  # only renamed in the settings so far
    box.mails[1].labels = {INBOX, "Type/Work", "Priority/3 Low"}
    r.tidy(box, state, config(categories=renamed))
    assert state.corrections() == [] and state.verdict(1001)["type"] == "Work"


def test_corrections_to_dropped_categories_are_not_shown_to_the_ai(state):
    box = FakeBox([mail(1)])
    r.sort_mail(box, state, config(), ask=everything_is("Social", "3 Low"))
    box.mails[1].labels = {INBOX, "Type/Jobs", "Priority/3 Low"}
    r.tidy(box, state, config())
    box.mails[2] = mail(2)
    prompts = []
    r.sort_mail(box, state, config(categories=OWN), ask=lambda p, s: prompts.append(p) or '{"emails": []}')
    assert "Jobs" not in prompts[0]


def test_hidden_labels_leave_the_inbox_once_and_come_back(state):
    box = FakeBox([mail(1), mail(2)])
    r.sort_mail(box, state, config(), ask=everything_is("Promotions", "3 Low"))  # sorted before anything was hidden
    settings = config(run=RunConfig(hide=["Promotions"]))
    r.tidy(box, state, settings)
    assert all(INBOX not in m.labels and "Type/Promotions" in m.labels for m in box.mails.values())
    box.mails[1].labels.add(INBOX)
    r.tidy(box, state, settings)
    assert INBOX in box.mails[1].labels  # the user moved it back, so it stays
    del box.mails[1]
    assert r.unhide(box, state) == 1 and INBOX in box.mails[2].labels and state.hidden() == []


def test_urgent_mail_of_a_hidden_type_stays_in_the_inbox(state):
    box = FakeBox([mail(1)])
    r.sort_mail(box, state, config(run=RunConfig(hide=["Money"])), ask=everything_is("Money", "1 Act now"))
    assert INBOX in box.mails[1].labels


def test_mail_labelled_elsewhere_is_remembered_and_costs_nothing(state):
    """A new computer starts with an empty memory, but the labels are already in Gmail."""
    box = FakeBox([mail(1)])
    box.mails[1].labels |= {"Type/Jobs", "Priority/3 Low"}

    def no_ai(*_):
        raise AssertionError("already labelled")

    r.sort_mail(box, state, config(), dry_run=True, ask=no_ai)
    assert not state.is_sorted(1001)
    r.sort_mail(box, state, config(), ask=no_ai)
    assert state.verdict(1001)["type"] == "Jobs" and box.mails[1].labels == {INBOX, "Type/Jobs", "Priority/3 Low"}


def test_few_emails_bring_few_corrections_and_the_same_sender_first(state):
    for i in range(20):
        sender = "n@shop.example" if i == 0 else f"s{i}@other.example"
        state.record_sorted(i, sender, f"subject {i}", "Jobs", "3 Low")
        state.record_correction(i, "Money", "3 Low")
    prompts = []
    r.sort_mail(FakeBox([mail(1)]), state, config(), ask=lambda p, s: prompts.append(p) or '{"emails": []}')
    assert prompts[0].count("other.example") == 7 and '"from": "n@shop.example"' in prompts[0]
    assert state.usage(1)[0] == 1 and state.usage(1)[1] > 100  # no count from this AI, so an estimate


def test_memory_from_an_older_version_gets_room_for_summaries(tmp_path):
    import sqlite3

    old = sqlite3.connect(tmp_path / "state.db")
    old.execute("CREATE TABLE sorted (msgid INTEGER PRIMARY KEY, sender TEXT, subject TEXT, type TEXT, importance TEXT, at REAL)")
    old.execute("INSERT INTO sorted VALUES (1, 'a', 's', 'Jobs', '3 Low', 1)")
    old.commit()
    old.close()
    state = State(tmp_path / "state.db")
    assert state.verdict(1)["summary"] == ""
    state.record_sorted(1, "a", "s", "Jobs", "3 Low", "Interview on Tuesday")
    state.record_sorted(1, "a", "s", "Jobs", "2 Worth reading")  # a later change of label keeps it
    assert (state.verdict(1)["summary"], state.verdict(1)["importance"]) == ("Interview on Tuesday", "2 Worth reading")
    state.close()


def test_unsubscribing_has_a_daily_limit_and_random_waits(state, monkeypatch):
    waits = []
    monkeypatch.setattr(r.time, "sleep", waits.append)
    monkeypatch.setattr(r, "unsubscribe", lambda *_, **__: u.Result("done", "ok"))
    settings = config(unsubscribe=UnsubscribeConfig(daily_limit=2))
    box = FakeBox([mail(i, f"s{i}@shop.example") for i in range(1, 4)])
    for m in box.mails.values():
        m.labels.add(r.DO_IT)
    r.apply_choices(box, state, settings)
    assert [r.DO_IT in m.labels for m in box.mails.values()] == [False, False, True]  # the third waits for tomorrow
    assert waits[0] == 0 and r.BETWEEN[0] - 1 < waits[1] <= r.BETWEEN[1]
    with pytest.raises(ConfigError, match="tomorrow"):
        r.unsubscribe_from(box, state, settings, "s3@shop.example")


def test_when_the_provider_refuses_to_send_no_more_is_sent_that_day(state, monkeypatch):
    monkeypatch.setattr(r.time, "sleep", lambda _: None)
    monkeypatch.setattr(r, "unsubscribe", lambda *_, **__: u.Result("failed", "sending limit", stop=True))
    box = FakeBox([mail(1), mail(2, "b@y.example")])
    assert r.unsubscribe_from(box, state, config(), "n@shop.example") == st.FAILED
    with pytest.raises(ConfigError):
        r.unsubscribe_from(box, state, config(), "b@y.example")
