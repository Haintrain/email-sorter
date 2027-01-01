import imaplib

import pytest

from email_sorter.contract import MailLost, MailRefused, Meta, Query, clean
from email_sorter.modules import gmail
from email_sorter.modules.gmail import (
    Mailbox, decode_label, encode_label, group_fetch, parse_labels, parse_message, parse_meta, quote, search_text,
)  # fmt: skip

HEAD = rb'7 (UID 42 X-GM-MSGID 1885704916203636117 X-GM-LABELS ("\\Inbox" "Type/Jobs" "Priority/2 Worth reading" Payslips) FLAGS (\Seen) BODY[]<0> {5}'


def test_meta_reads_ids_labels_and_seen():
    meta = parse_meta(HEAD)
    assert meta == Meta(42, 1885704916203636117, {"\\Inbox", "Type/Jobs", "Priority/2 Worth reading", "Payslips"}, True)


def test_labels_with_brackets_and_quotes():
    assert parse_labels(rb'1 (X-GM-LABELS ("a (b)" "say \"hi\"") UID 3)') == {"a (b)", 'say "hi"'}
    assert parse_labels(rb"1 (X-GM-LABELS () UID 3)") == set()


def test_group_fetch_joins_attributes_that_follow_the_literal():
    data = [(b"1 (UID 5 BODY[] {3}", b"abc"), b" FLAGS (\\Seen))", (b"2 (UID 6 BODY[] {3}", b"def"), b")", b"3 (UID 7 FLAGS ())"]
    records = group_fetch(data)
    assert [r[1] for r in records] == [b"abc", b"def", b""]
    assert parse_meta(records[0][0]).seen and not parse_meta(records[1][0]).seen


def test_html_mail_becomes_text_without_padding():
    raw = (
        b"From: Shop <News@Shop.example>\r\nSubject: =?utf-8?q?Sale_=F0=9F=8E=89?=\r\n"
        b"Authentication-Results: mx.google.com; dkim=pass header.i=@shop.example\r\n"
        b"List-Unsubscribe: <https://shop.example/u>\r\nContent-Type: text/html; charset=utf-8\r\n\r\n"
        b"<style>p{color:red}</style><p>Big\xcd\x8f \xe2\x80\x8c sale</p>"
    )
    m = parse_message(Meta(1, 2, set(), False), raw)
    assert (m.sender, m.name, m.subject, m.text) == ("news@shop.example", "Shop", "Sale 🎉", "Big sale")
    assert m.authenticated


def test_a_forged_verdict_below_gmails_is_ignored():
    raw = (
        b"Authentication-Results: mx.google.com; dkim=fail\r\n"
        b"Authentication-Results: mx.google.com; dkim=pass\r\nFrom: a@b.example\r\n\r\nx"
    )
    assert not parse_message(Meta(1, 2, set(), False), raw).authenticated


def test_truncated_base64_and_odd_charset_do_not_crash():
    raw = b"From: a@b.example\r\nContent-Type: text/plain; charset=nope\r\nContent-Transfer-Encoding: base64\r\n\r\naGVsbG8gd29ybG"
    assert parse_message(Meta(1, 2, set(), False), raw).text.startswith("hello wor")


def test_quote_and_clean():
    assert quote('a "b" \\c') == '"a \\"b\\" \\\\c"'
    assert clean(" a\u200b\n\n b ") == "a b"


class FakeConn:
    def __init__(self):
        self.calls = []

    def list(self):
        return "OK", [rb'(\HasNoChildren) "/" "INBOX"', rb'(\All \HasNoChildren) "/" "[Gmail]/Alle Nachrichten"']

    def uid(self, *args):
        self.calls.append(args)
        return "OK", [b"3 9"] if args[0] == "SEARCH" else [None]


def test_commands_sent_to_gmail():
    conn = FakeConn()
    box = Mailbox(conn)
    assert box._all_mail() == "[Gmail]/Alle Nachrichten"
    assert box.search(Query(label="x y")) == [3, 9]
    box.add_labels(9, ["Type/Jobs", "Priority/3 Low"])
    box.remove_labels(9, ["\\Inbox", "Type/Jobs"])
    assert conn.calls == [
        ("SEARCH", "X-GM-RAW", '"label:\\"x y\\""'),
        ("STORE", "9", "+X-GM-LABELS", '("Type/Jobs" "Priority/3 Low")'),
        ("STORE", "9", "-X-GM-LABELS", '(\\Inbox "Type/Jobs")'),
    ]


def test_archive_labels_before_leaving_the_inbox_and_undo_reverses_it():
    conn = FakeConn()
    Mailbox(conn).archive([3, 9], "Old mail")
    Mailbox(conn).archive([3, 9], "Old mail", undo=True)
    assert conn.calls == [
        ("STORE", "3,9", "+X-GM-LABELS.SILENT", '("Old mail")'),
        ("STORE", "3,9", "-X-GM-LABELS.SILENT", "(\\Inbox)"),
        ("STORE", "3,9", "+X-GM-LABELS.SILENT", "(\\Inbox)"),
        ("STORE", "3,9", "-X-GM-LABELS.SILENT", '("Old mail")'),
    ]


@pytest.mark.parametrize(
    "name, wire",
    [("Priority/1 Act now", "Priority/1 Act now"), ("Type/Q & A", "Type/Q &- A"), ("Type/Café", "Type/Caf&AOk-"),
     ("Type/仕事", "Type/&TtVOiw-"), ("Type/🎮 a-b", "Type/&2Dzfrg- a-b")],
)  # fmt: skip
def test_any_label_name_survives_the_trip(name, wire):
    assert encode_label(name) == wire and decode_label(wire) == name
    assert name in parse_labels(f'1 (X-GM-LABELS ("{wire}") UID 5)'.encode())


def test_new_mail_is_noticed_once():
    class Conn(FakeConn):
        news = [b"7"]

        def noop(self):
            return "OK", [b""]

        def response(self, code):
            now, self.news = self.news, [None]
            return code, now

    box = Mailbox(Conn())
    assert box.has_new_mail() and not box.has_new_mail()
    assert box.find(1234) == 3 and box.conn.calls[-1] == ("SEARCH", "X-GM-MSGID", "1234")


def test_mail_goes_back_to_the_inbox_as_a_system_label():
    conn = FakeConn()
    Mailbox(conn).add_labels(9, ["\\Inbox"])
    assert conn.calls == [("STORE", "9", "+X-GM-LABELS", "(\\Inbox)")]


def test_searches_in_gmails_language():
    assert search_text(Query(inbox=True, unread=True, newer_than=14)) == "in:inbox is:unread newer_than:14d"
    assert search_text(Query(newer_than=30, sent=False)) == "newer_than:30d -in:sent"
    assert search_text(Query(sent=True, to="shop.example")) == "in:sent to:shop.example"
    assert search_text(Query(sender="shop.example", purchase=True, newer_than=365)).startswith("from:shop.example {subject:receipt ")


@pytest.mark.parametrize(
    "error, kind",
    [(imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials"), MailRefused),
     (imaplib.IMAP4.error("[ALERT] Too many simultaneous connections"), MailRefused),
     (imaplib.IMAP4.error("[UNAVAILABLE] Temporary System Error"), MailLost), (imaplib.IMAP4.abort("socket error"), MailLost), (OSError("no Wi-Fi"), MailLost)],
)  # fmt: skip
def test_a_refused_sign_in_is_told_from_a_passing_fault(monkeypatch, error, kind):
    class Conn:
        def __init__(self, *_, **__):
            pass

        def login(self, *_):
            raise error

    monkeypatch.setattr(gmail.imaplib, "IMAP4_SSL", Conn)
    with pytest.raises(kind):
        gmail.connect("me@x.example", "pw")


def test_a_connection_that_breaks_later_is_reported_as_lost():
    class Conn(FakeConn):
        def noop(self):
            raise imaplib.IMAP4.abort("gone")

    box = Mailbox(gmail._Checked(Conn()))
    with pytest.raises(MailLost):
        box.has_new_mail()
    box.search(Query(label="Café"))
    assert box.conn._conn.literal == 'label:"Café"'.encode()
