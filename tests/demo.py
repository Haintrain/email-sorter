"""The control panel with a made-up mailbox, to try it and take screenshots without a real account or AI.

python tests/demo.py            then open the address it prints
"""

import csv
import json
import os
import random
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

from email_sorter import config as cfg
from email_sorter.contract import INBOX, MailError, Meta, Query, SenderLine
from email_sorter.modules.gmail import parse_message, search_text

ADDRESS = "sam@gmail.example"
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


SUMMARIES = {
    "mia@family.example": "Dinner at hers on Sunday at 6, asks you to bring dessert",
    "billing@power.example": "Power bill, $140, due Friday",
    "jobs@harbour.example": "Interview offered Tuesday at 10, wants a reply today",
    "orders@shop.example": "Monstera and a pot arrive Thursday between 9 and 12",
    "posts@studio.example": "Part 12 of the comic is up, next one in two weeks",
    "digest@news.example": "Tram extension, a heat warning and three long reads",
    "security@accounts.example": "Sign-in from a Windows PC in your city this morning",
    "hello@fastfashion.example": "30% off everything until Sunday",
    "deals@travel.example": "Flights from $59 in February",
    "noreply@forum.example": "Most replies are about a workbench plan",
}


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
        body = f"Hi Sam,\n\n{subject}\n\nMore at https://{sender.split('@')[1]}/read?id=7.\n\nBest,\n{name}"
        return (
            f"Authentication-Results: mx.google.com; dkim=pass\r\nFrom: {name} <{sender}>\r\nTo: Sam <{ADDRESS}>\r\n"
            f"Subject: {subject}\r\nList-Unsubscribe: <https://{sender.split('@')[1]}/u>\r\n"
            f"Content-Type: text/plain; charset=utf-8\r\n\r\n{body}"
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

        query, found, now = search_text(query), [], time.time()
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

    def with_label(self, name, query=None):
        return [u for u in self.search(query or Query()) if name in self.mails[u][0].labels]

    def read_with_label(self, name):
        return [u for u in self.with_label(name) if self.mails[u][0].seen]

    def find(self, msgid):
        return next((u for u, (m, _) in self.mails.items() if m.msgid == msgid), None)

    def meta(self, uids):
        return [self.mails[u][0] for u in uids if u in self.mails]

    def messages(self, uids):
        return [parse_message(*self.mails[u]) for u in uids]

    headlines = messages

    def web_link(self, address, message):
        return f"https://mail.example/#{message.msgid:x}"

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
            "id": one["id"], "summary": SUMMARIES.get(known[0], ""), "type": known[3] if known[3] in types else types[-1], "importance": levels[min(known[4], len(levels) - 1)],
        })  # fmt: skip
    return json.dumps({"emails": answers})


# Old promotions: address, name, first and last year, emails a year. Bramble changed its name and website on the way.
JUNK = [
    ("hello@bigbramble.example", "Big Bramble", 2014, 2018, 260),
    ("hello@bigbramble.example", "Bramble", 2018, 2018, 20),
    ("hello@bramble.example", "Bramble", 2019, 2024, 310),
    ("hello@fastfashion.example", "Loom & Lane", 2016, 2024, 290),
    ("deals@travel.example", "Skyhopper", 2013, 2024, 130),
    ("offers@travel.example", "Skyhopper Last Minute", 2017, 2020, 90),
    ("noreply@forum.example", "Woodworkers Forum", 2013, 2016, 170),
    ("crust@pizza.example", "Slice Society", 2017, 2024, 210),
    ("news@vitamins.example", "Vita Barn", 2018, 2023, 150),
    ("club@gym.example", "Gym Club", 2015, 2019, 75),
    ("crate@boxes.example", "Mystery Crate Monthly", 2016, 2021, 60),
    ("play@towers.example", "Towers & Trolls <b>Online</b>", 2013, 2018, 45),
    ("info@gadgets.example", "", 2019, 2022, 30),
    ("learn@courses.example", "Learn Anything", 2015, 2023, 38),
]


def write_junk(folder, seed=2) -> int:
    """A made-up list for the page "All-time junk mail". Returns how many emails are in it."""
    luck, rows = random.Random(seed), []
    for address, name, first, last, yearly in JUNK:
        for year in range(first, last + 1):
            for _ in range(round(yearly * luck.uniform(0.7, 1.3))):
                at = datetime(year, 1, 1) + timedelta(days=luck.randrange(365), seconds=luck.randrange(86400))
                rows.append([f"{len(rows):x}", f"{at:%Y-%m-%d %H:%M:%S}", address, name])
    with open(Path(folder, "old-promotions.csv"), "w", encoding="utf-8-sig", newline="") as file:
        csv.writer(file).writerows([["message_id", "received", "sender", "sender_name"], *rows])
    return len(rows)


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
        if "--no-junk" not in sys.argv:
            write_junk(cfg.data_dir())
    cli.start_logging()
    box = DemoBox()
    print(panel.address(), flush=True)
    app.serve(connect=lambda *_: box, ask=demo_ai)


if __name__ == "__main__":
    main()
