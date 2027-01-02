"""A look back at old junk mail, for fun: numbers about the emails in a list of old promotions.

The list is kept apart from the app's memory, so that neither the statistics nor the unsubscribe suggestions can be
affected by it.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from .contract import OldMail
from .unsubscribe import PERSONAL_DOMAINS, organisation

SHARED = 5  # emails under the same name that two websites must each have sent to count as one sender
MOST = 10  # rows in the list of senders


def junk(rows: list[OldMail]) -> dict:
    mail = sorted(((row.day, row.sender, row.name) for row in rows), key=lambda one: one[0])
    if not mail:
        return {"total": 0}
    days = Counter(day for day, _, _ in mail)
    first, last = min(days), max(days)
    worst = min(days, key=lambda day: (-days[day], day))
    senders = _senders(mail)
    ranked = sorted(senders, key=lambda rows: (-len(rows), rows[0][0]))
    return {
        "total": len(mail),
        "first": first.isoformat(),
        "last": last.isoformat(),
        "senders": len(senders),
        "addresses": len({sender for _, sender, _ in mail}),
        "per_day": round(len(mail) / ((last - first).days + 1), 1),
        "worst_day": {"day": worst.isoformat(), "count": days[worst]},
        "streak": _streak(days),
        "years": _years(mail, ranked),
        "top": [_describe(rows) for rows in ranked[:MOST]],
    }


def _site(address: str) -> str:
    """The website an address belongs to. At a personal mail provider every address is somebody else."""
    site = organisation(address)
    return address if site in PERSONAL_DOMAINS else site


def _senders(mail: list) -> list[list]:
    """The emails of each sender. A sender is a website, or several that wrote under the same name."""
    sites, names = defaultdict(list), defaultdict(Counter)
    for row in mail:
        _, address, name = row
        site = _site(address)
        sites[site].append(row)
        if name and site != address:
            names[name.casefold()][site] += 1
    joined = {site: site for site in sites}

    def find(site: str) -> str:
        while joined[site] != site:
            site = joined[site]
        return site

    for counts in names.values():
        same = [site for site, count in counts.items() if count >= SHARED]
        for site in same[1:]:
            joined[find(site)] = find(same[0])
    senders = defaultdict(list)
    for site, rows in sites.items():
        senders[find(site)] += rows
    return [sorted(rows, key=lambda row: row[0]) for rows in senders.values()]


def _name(rows: list) -> str:
    """The name used most, or the website if there never was one."""
    names = Counter(name for _, _, name in rows if name)
    return names.most_common(1)[0][0] if names else _site(rows[0][1])


def _describe(rows: list) -> dict:
    sites = Counter(_site(address) for _, address, _ in rows)
    return {
        "name": _name(rows),
        "sites": [site for site, _ in sites.most_common()],
        "count": len(rows),
        "first": rows[0][0].year,
        "last": rows[-1][0].year,
    }


def _years(mail: list, ranked: list) -> list[dict]:
    """Every year from the first to the last, also the quiet ones, with its worst sender under the name of that time."""
    counts = Counter(day.year for day, _, _ in mail)
    worst: dict[int, list] = {}
    for rows in ranked:  # the worst of all time comes first, so it wins a tie
        by_year = defaultdict(list)
        for row in rows:
            by_year[row[0].year].append(row)
        for year, part in by_year.items():
            if len(part) > len(worst.get(year, [])):
                worst[year] = part
    return [
        {"year": year, "count": counts[year], "worst": {"name": _name(worst[year]), "count": len(worst[year])} if year in worst else None}
        for year in range(min(counts), max(counts) + 1)
    ]


def _streak(days) -> dict:
    """The longest run of days that each had at least one."""
    best, length, before = {"days": 0}, 0, None
    for day in sorted(days):
        length = length + 1 if before and day - before == timedelta(days=1) else 1
        if length > best["days"]:
            best = {"days": length, "from": (day - timedelta(days=length - 1)).isoformat(), "to": day.isoformat()}
        before = day
    return best
