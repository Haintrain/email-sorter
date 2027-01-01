"""The control panel with a made-up mailbox, to try it and take screenshots without a real account or AI.

python tests/demo.py            then open the address it prints
"""

import json
import os
import random
import sys
import tempfile
import time
from pathlib import Path

from email_sorter import config as cfg
from email_sorter.mailbox import INBOX, MailError, Meta, SenderLine, parse_message

ADDRESS = "sam@gmail.example"
LETTER = """<html><head><style>.big{font-size:28px}</style></head><body bgcolor="#eef3ea">
<div style="display:none">Preview text that nobody should see</div>
<table width="600" align="center"><tr><td><img src="https://track.example/o.gif" width="1" height="1">
<img src="https://shop.example/logo.png" alt="Fern &amp; Pot" width="200"></td></tr>
<tr><td class="big">Your plants are on their way</td></tr>
<tr><td><p>Hi Sam,</p><p>We packed your order this morning. It should arrive on <b>Thursday</b> between 9 and 12.</p>
<ul><li>Monstera, medium</li><li>Terracotta pot, 20 cm</li></ul>
<p><a href="https://shop.example/track/4411">Follow the delivery</a> or <a href="javascript:alert(1)">cancel it</a>.</p>
<script>document.title = "stolen"; fetch("/api/status")</script>
<form action="https://evil.example"><input name="password"><button>Sign in</button></form>
</td></tr></table></body></html>"""

# sender, name, subject, type, importance, how often it is opened, emails per month
SENDERS = [
    ("mia@family.example", "Mia Torres", "Dinner on Sunday?", "Personal", 1, 0.95, 5),
    ("billing@power.example", "Northside Power", "Your bill is due on Friday", "Money", 0, 0.9, 2),
    ("jobs@harbour.example", "Harbour Design Studio", "Interview: can you do Tuesday at 10?", "Jobs", 0, 1.0, 1),
    ("orders@shop.example", "Fern & Pot", "Your plants are on their way", "Orders", 1, 0.8, 4),
    ("posts@studio.example", "Inkwell Comics", "New page: The Lighthouse, part 12", "Creators", 1, 0.7, 8),
    ("digest@news.example", "The Morning Digest", "Five things to read today", "Newsletters", 2, 0.3, 26),
    ("security@accounts.example", "Cloudbox", "New sign-in on Windows", "Accounts", 2, 0.5, 3),
    ("hello@fastfashion.example", "Loom & Lane", "48 hours only: 30% off everything", "Promotions", 3, 0.0, 30),
    ("deals@travel.example", "Skyhopper", "Flights from $59. Where to next?", "Promotions", 3, 0.02, 20),
    ("noreply@forum.example", "Woodworkers Forum", "12 new replies in threads you follow", "Social", 2, 0.05, 17),
]


class DemoBox:
    """Stands in for Gmail. Understands the searches the app makes, more or less."""

    def __init__(self, days=180, seed=4):
        luck, now = random.Random(seed), time.time()
        mails = []
        for sender, name, subject, type_, level, opened, monthly in SENDERS:
            for _ in range(max(1, round(monthly * days / 30))):
                at = now - luck.random() ** 1.1 * days * 86400
                hour = luck.choices(range(24), [1, 1, 1, 1, 1, 2, 5, 9, 12, 13, 12, 10, 8, 8, 9, 9, 8, 8, 7, 6, 5, 4, 3, 2])[0]
                at = min(at - at % 86400 + hour * 3600 + luck.random() * 3600 + time.timezone, now - luck.random() * 7200)
                mails.append([at, sender, name, subject, type_, level, luck.random() < opened])
        self.mails, level_of = {}, {s[2]: s[4] for s in SENDERS}
        for uid, (at, sender, name, subject, type_, level, seen) in enumerate(sorted(mails), 1):
            meta = Meta(uid, (1 << 60) + uid, {INBOX} if now - at < 30 * 86400 else set(), seen, at=at)
            self.mails[uid] = [meta, self._raw(sender, name, subject)]
            if level_of[subject] == 0 and now - at < 10 * 86400:
                meta.seen = False  # so that something is urgent
        self.labels, self.news = {"INBOX"}, True
        self.answers = {(s[0], s[2]): (s[3], s[4]) for s in SENDERS}

    @staticmethod
    def _raw(sender, name, subject) -> bytes:
        html = "shop.example" in sender
        body = LETTER if html else f"Hi Sam,\n\n{subject}\n\nMore at https://{sender.split('@')[1]}/read?id=7.\n\nBest,\n{name}"
        verdict = "fail" if "travel" in sender else "pass"
        return (
            f"Authentication-Results: mx.google.com; dkim={verdict}\r\nFrom: {name} <{sender}>\r\nTo: Sam <{ADDRESS}>\r\n"
            f"Subject: {subject}\r\nList-Unsubscribe: <https://{sender.split('@')[1]}/u>\r\n"
            f"Content-Type: text/{'html' if html else 'plain'}; charset=utf-8\r\n\r\n{body}"
        ).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def has_new_mail(self):
        now, self.news = self.news, False
        return now

    def search(self, query):
        import re

        found, now = [], time.time()
        age = re.search(r"newer_than:(\d+)d", query)
        older = re.search(r"older_than:(\d+)d", query)
        sender = re.search(r"(?<!\S)from:(\S+)", query)
        label = re.search(r'label:"(.+?)"', query)
        words = [w for w in query.lower().split() if ":" not in w and "{" not in w]
        if "in:sent" in query.split():
            return []
        for uid, (meta, raw) in self.mails.items():
            keep = not age or now - meta.at < int(age[1]) * 86400
            keep &= not older or now - meta.at > int(older[1]) * 86400
            keep &= "in:inbox" not in query or INBOX in meta.labels
            keep &= "is:unread" not in query or not meta.seen
            keep &= not sender or sender[1].encode() in raw
            keep &= not label or label[1] in meta.labels
            keep &= "subject:" not in query and all(w.encode() in raw.lower() for w in words)
            if keep:
                found.append(uid)
        return found

    def with_label(self, name, query=""):
        return [u for u in self.search(query) if name in self.mails[u][0].labels]

    def read_with_label(self, name):
        return [u for u in self.with_label(name) if self.mails[u][0].seen]

    def find(self, msgid):
        return next((u for u, (m, _) in self.mails.items() if m.msgid == msgid), None)

    def meta(self, uids):
        return [self.mails[u][0] for u in uids if u in self.mails]

    def messages(self, uids):
        return [parse_message(*self.mails[u]) for u in uids]

    headlines = messages

    def whole(self, uid, limit):
        return tuple(self.mails[uid])

    def sender_lines(self, uids):
        return [SenderLine(m.uid, m.sender, m.name, m.seen, True, m.msgid, m.at) for m in self.messages(uids)]

    def set_seen(self, uid, seen):
        self.mails[uid][0].seen = seen

    def create_labels(self, names):
        self.labels |= set(names)

    def label_names(self):
        return {name.lower() for name in self.labels}

    def rename_label(self, old, new):
        if old not in self.labels:
            raise MailError("no such label")
        self.labels = self.labels - {old} | {new}
        for meta, _ in self.mails.values():
            if old in meta.labels:
                meta.labels = meta.labels - {old} | {new}

    def add_labels(self, uid, names):
        self.mails[uid][0].labels |= set(names)

    def remove_labels(self, uid, names):
        self.mails[uid][0].labels -= set(names)


def demo_ai(prompt, schema):
    """Knows the answer for the made-up senders."""
    kinds = schema["properties"]["emails"]["items"]["properties"]
    types, levels = kinds["type"]["enum"], kinds["importance"]["enum"]
    emails, _ = json.JSONDecoder().raw_decode(prompt[prompt.index('[{"id"') :])
    answers = []
    for one in emails:
        known = next((s for s in SENDERS if s[0] in one["from"]), SENDERS[1])
        answers.append({
            "id": one["id"], "type": known[3] if known[3] in types else types[-1], "importance": levels[min(known[4], len(levels) - 1)],
        })  # fmt: skip
    return json.dumps({"emails": answers})


def main():
    os.environ.setdefault("EMAIL_SORTER_HOME", tempfile.mkdtemp(prefix="email-sorter-demo-"))
    os.environ.setdefault(cfg.PASSWORD_ENV, "demo")
    os.environ.setdefault("EMAIL_SORTER_PORT", "47616")
    from email_sorter import app, cli, panel, state

    if "--new" not in sys.argv:
        cfg.settings_file().write_text(f'email = "{ADDRESS}"\n[run]\nhide = ["4 Noise"]\n', encoding="utf-8")
        memory, luck, now = state.State(Path(cfg.data_dir(), "state.db")), random.Random(1), time.time()
        memory.set_meta("opens_since", str(now - 9 * 86400))
        with memory.db:
            for i in range(60):
                sender, arrived = luck.choice(SENDERS[:6])[0], now - luck.random() * 8 * 86400
                wait = luck.lognormvariate(8, 1.3)
                memory.db.execute("INSERT INTO opens VALUES (?,?,?,?,?,1)", (i, 10**6 + i, sender, arrived, arrived + wait))
        memory.set_sender("gone@oldshop.example", state.UNSUBSCRIBED, name="Old Shop", detail="one-click unsubscribe", received=84)
        memory.set_sender("club@gym.example", state.MANUAL, name="Gym Club", detail="https://gym.example/u", received=31)
        memory.close()
    cli.start_logging()
    box = DemoBox()
    print(panel.address(), flush=True)
    app.serve(connect=lambda *_: box, ask=demo_ai)


if __name__ == "__main__":
    main()
