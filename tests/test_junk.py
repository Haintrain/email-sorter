import csv

from email_sorter import junk, layer
from email_sorter.config import Config


def look(folder):
    return junk.junk(layer.old_mail(Config("me@x.example"), folder))


def write(folder, rows, name="old-mail.csv"):
    """rows: (day, address, name), with a message_id as a fourth value if it matters"""
    with open(folder / name, "w", encoding="utf-8-sig", newline="") as file:
        out = csv.writer(file)
        out.writerow(["message_id", "received", "sender", "sender_name"])
        for i, (day, sender, sender_name, *msgid) in enumerate(rows):
            out.writerow([msgid[0] if msgid else f"{name}{i}", f"{day} 09:30:00", sender, sender_name])


def test_the_counts(tmp_path):
    write(tmp_path, [
        ("2020-12-30", "a@lane.example", "Loom & Lane"), ("2020-12-31", "a@lane.example", "Loom & Lane"),
        ("2021-01-01", "a@lane.example", "Loom & Lane"), ("2021-01-01", "b@sky.example", "Skyhopper"),
        ("2021-01-08", "b@sky.example", "Skyhopper"), ("2023-01-02", "b@sky.example", "Skyhopper"),
    ])  # fmt: skip
    data = look(tmp_path)
    assert (data["total"], data["senders"], data["addresses"]) == (6, 2, 2)
    assert (data["first"], data["last"], data["per_day"]) == ("2020-12-30", "2023-01-02", 0.0)
    assert data["worst_day"] == {"day": "2021-01-01", "count": 2}
    assert data["streak"] == {"days": 3, "from": "2020-12-30", "to": "2021-01-01"}
    assert [(y["year"], y["count"]) for y in data["years"]] == [(2020, 2), (2021, 3), (2022, 0), (2023, 1)]
    assert [y["worst"] and y["worst"]["name"] for y in data["years"]] == ["Loom & Lane", "Skyhopper", None, "Skyhopper"]
    assert data["top"][1] == {"name": "Skyhopper", "sites": ["sky.example"], "count": 3, "first": 2021, "last": 2023}


def test_average_counts_both_ends(tmp_path):
    write(tmp_path, [("2021-01-01", "a@x.example", "X")] * 3 + [("2021-01-02", "a@x.example", "X")])
    assert look(tmp_path)["per_day"] == 2.0


def test_only_the_top_ten(tmp_path):
    write(tmp_path, [("2021-01-01", f"a@shop{n}.example", f"Shop {n}") for n in range(12) for _ in range(n + 1)])
    data = look(tmp_path)
    assert data["senders"] == 12 and [s["count"] for s in data["top"]] == list(range(12, 2, -1))


def test_a_website_is_one_sender_whatever_the_address_or_name(tmp_path):
    write(tmp_path, [
        ("2021-01-01", "news@mail.shop.com.au", "Shop"), ("2021-01-02", "Deals@shop.com.au", "Shop Deals"),
        ("2021-01-03", "deals@shop.com.au", "Shop Deals"),
    ])  # fmt: skip
    data = look(tmp_path)
    assert data["senders"] == 1 and data["addresses"] == 2
    assert data["top"][0]["name"] == "Shop Deals" and data["top"][0]["sites"] == ["shop.com.au"]


def test_a_renamed_company_is_one_sender_under_the_name_of_the_time(tmp_path):
    old = [("2020-05-01", "hi@bigfern.example", "Big Fern")] * 7 + [("2020-06-01", "hi@bigfern.example", "Fern")] * junk.SHARED
    new = [("2021-05-01", "hi@fern.example", " FERN")] * 9
    write(tmp_path, old + new)
    data = look(tmp_path)
    assert data["senders"] == 1 and data["top"][0]["sites"] == ["bigfern.example", "fern.example"]
    assert [y["worst"]["name"] for y in data["years"]] == ["Big Fern", "FERN"]


def test_a_name_seen_a_few_times_joins_nobody(tmp_path):
    few = junk.SHARED - 1
    write(tmp_path, [("2021-01-01", "a@one.example", "News")] * 9 + [("2021-01-01", "a@two.example", "News")] * few)
    assert look(tmp_path)["senders"] == 2


def test_people_at_a_mail_provider_stay_apart(tmp_path):
    write(tmp_path, [("2021-01-01", f"{who}@gmail.com", "Sam") for who in ("sam1", "sam2") for _ in range(9)])
    data = look(tmp_path)
    assert data["senders"] == 2 and data["top"][0]["sites"] == ["sam1@gmail.com"]


def test_missing_names(tmp_path):
    write(tmp_path, [("2021-01-01", "a@one.example", "")] * 9 + [("2021-01-01", "a@two.example", " ")] * 8
          + [("2021-01-01", "b@three.example", ""), ("2021-01-01", "b@three.example", "Three")])  # fmt: skip
    assert [s["name"] for s in look(tmp_path)["top"]] == ["one.example", "two.example", "Three"]


def test_an_email_in_two_lists_counts_once(tmp_path):
    write(tmp_path, [("2021-01-01", "a@x.example", "X", "1"), ("2021-01-02", "a@x.example", "X", "2")])
    write(tmp_path, [("2021-01-02", "a@x.example", "X", "2"), ("2021-01-03", "a@x.example", "X", "3")], "more.csv")
    assert look(tmp_path)["total"] == 3


def test_no_data(tmp_path):
    assert look(tmp_path) == {"total": 0} and not layer.old_mail_files(tmp_path)
    (tmp_path / "other.csv").write_text("date,amount\n2021-01-01,5\n", "utf-8")
    (tmp_path / "empty.csv").write_text("", "utf-8")
    assert look(tmp_path) == {"total": 0} and not layer.old_mail_files(tmp_path)
    write(tmp_path, [])
    assert look(tmp_path) == {"total": 0}


def test_broken_lines_are_left_out(tmp_path):
    write(tmp_path, [("2021-01-01", "a@x.example", "X"), ("soon", "a@x.example", "X"), ("2021-01-01", "", "X")])
    with open(tmp_path / "old-mail.csv", "ab") as file:
        file.write(b"cut off\n9,2021-01-02 10:00:00,a@x.example,\xff\n")
    assert look(tmp_path)["total"] == 2
