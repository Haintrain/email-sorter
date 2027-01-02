import socket

import pytest

from email_sorter import unsubscribe as u
from email_sorter.config import UnsubscribeConfig
from email_sorter.contract import MailRefused, Message, SenderLine
from email_sorter.modules import one_click

ONE_CLICK = "List-Unsubscribe=One-Click"


def mail(header, post="", ok=True):
    return Message(1, 1, set(), False, sender="n@shop.example", unsubscribe=header, unsubscribe_post=post, authenticated=ok)


def refuse(*_):
    raise AssertionError("must not be called")


def test_one_click_is_used_when_offered():
    seen = []
    result = u.unsubscribe(mail("<mailto:u@shop.example>, <https://shop.example/u?a=1>", ONE_CLICK), "me@x.example",
                           post=lambda url: seen.append(url) or 202, send=refuse)
    assert result.status == "done" and seen == ["https://shop.example/u?a=1"]


def test_a_plain_link_is_never_posted_to():
    result = u.unsubscribe(mail("<https://shop.example/u>"), "me@x.example", post=refuse, send=refuse)
    assert (result.status, result.detail) == ("manual", "https://shop.example/u")


def test_mailto_is_used_when_one_click_fails():
    sent = []
    result = u.unsubscribe(mail("<https://shop.example/u>, <mailto:u@shop.example?subject=stop%20123>", ONE_CLICK),
                           "me@x.example", post=lambda url: 302, send=lambda m, *_: sent.append(m))
    assert result.status == "done"
    assert (sent[0]["To"], sent[0]["Subject"]) == ("u@shop.example", "stop 123")


def test_unverified_senders_get_no_answer():
    assert u.unsubscribe(mail("<https://x.example/u>", ONE_CLICK, ok=False), "me", post=refuse, send=refuse).status == "failed"


@pytest.mark.parametrize("target", ["mailto:a@b.example,c@d.example", "mailto:", "mailto:a@b.example%0ABcc:x@y.example"])
def test_mailto_must_be_one_plain_address(target):
    with pytest.raises(ValueError):
        u.unsubscribe_mail(target, "me@x.example")


@pytest.mark.parametrize("ip", ["127.0.0.1", "192.168.1.1", "169.254.169.254", "::1"])
def test_links_into_the_home_network_are_refused(monkeypatch, ip):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (ip, 443))])
    with pytest.raises(ValueError, match="public"):
        one_click.request("https://router.example/reset")


def test_plain_http_is_refused():
    with pytest.raises(ValueError):
        one_click.request("http://shop.example/u")


def test_organisation():
    assert u.organisation("a@mail.shop.com.au") == "shop.com.au"
    assert u.organisation("a@news.shop.com") == "shop.com"
    assert u.organisation("a@shop.io") == "shop.io"


def test_counting_and_threshold():
    lines = [SenderLine(i, "n@shop.example", "Shop", i == 0, True) for i in range(10)]
    lines += [SenderLine(50, "bank@b.example", "Bank", False, False)] * 9
    (stats,) = u.count_senders(lines)
    assert (stats.received, stats.opened, stats.latest_uid) == (10, 1, 9)
    assert u.is_unread_sender(stats, UnsubscribeConfig())
    assert not u.is_unread_sender(stats, UnsubscribeConfig(max_read_rate=0.05))
    assert not u.is_unread_sender(stats, UnsubscribeConfig(min_emails=11))


def test_a_site_that_refuses_is_not_worked_around():
    result = u.unsubscribe(mail("<https://shop.example/u>, <mailto:u@shop.example>", ONE_CLICK), "me@x.example", post=lambda url: 429, send=refuse)
    assert (result.status, result.detail) == ("manual", "https://shop.example/u")


def test_without_permission_for_links_only_the_email_is_sent():
    sent = []
    both = mail("<https://shop.example/u>, <mailto:u@shop.example>", ONE_CLICK)
    assert u.unsubscribe(both, "me@x.example", post=None, send=sent.append).status == "done" and len(sent) == 1
    assert u.unsubscribe(mail("<https://shop.example/u>", ONE_CLICK), "me@x.example", post=None, send=refuse).status == "manual"


def test_a_refusal_to_send_stops_the_rest():
    def no(_):
        raise MailRefused("sending limit")

    assert u.unsubscribe(mail("<mailto:u@shop.example>"), "me@x.example", post=None, send=no).stop
