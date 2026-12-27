"""email-sorter setup | run | tell | review | status"""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import sys
import time
from logging.handlers import RotatingFileHandler

from . import config as cfg
from . import state as st
from .classify import ClassifyError
from .mailbox import Mailbox, MailError
from .run import archive_old, is_due, run, tidy, unsubscribe_from
from .state import State

log = logging.getLogger("email_sorter")


def open_state() -> State:
    return State(cfg.data_dir() / "state.db")


def toml(value: str) -> str:
    """A JSON string is also a valid TOML string, as long as emoji are left as they are."""
    return json.dumps(value, ensure_ascii=False)


def start_logging() -> None:
    log.setLevel(logging.INFO)
    file = RotatingFileHandler(cfg.data_dir() / "email-sorter.log", maxBytes=500_000, backupCount=2, encoding="utf-8")
    file.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(file)
    if sys.stdout:  # there is none under pythonw, which the scheduled task uses
        log.addHandler(logging.StreamHandler(sys.stdout))


def cmd_setup(args) -> int:
    path = cfg.data_dir() / "config.toml"
    if path.exists():
        address = cfg.load().email
        print(f"Keeping your settings in {path}")
        try:
            with Mailbox.connect(address, cfg.get_password(address)):
                print("Your saved Gmail sign-in still works.")
                return 0
        except (cfg.ConfigError, MailError):
            pass  # ask for a new password below
    else:
        address = input("Your Gmail address: ").strip()
        about = input("What matters to you in your inbox? One line, or leave empty: ").strip()
    print("Make an app password at https://myaccount.google.com/apppasswords (needs 2-Step Verification).")
    password = getpass.getpass("Paste the 16-letter app password (it stays hidden): ").replace(" ", "")
    with Mailbox.connect(address, password):
        print("Signed in to Gmail.")
    cfg.set_password(address, password)
    if not path.exists():
        path.write_text(f"email = {toml(address)}\nabout_me = {toml(about)}\n", encoding="utf-8")
        print(f"Settings saved in {path}. config.example.toml lists everything you can add.")
    print("Try it without changing anything:  email-sorter run --dry-run")
    return 0


def cmd_run(args) -> int:
    start_logging()
    state = open_state()
    try:
        config = cfg.load()
        full = args.force or args.dry_run or is_due(state, config.run.min_hours_between_runs)
        password = cfg.get_password(config.email)
        with Mailbox.connect(config.email, password) as box:
            if full:
                run(box, state, config, password, dry_run=args.dry_run)
            else:
                tidy(box, state, config)
        state.set_meta("last_error", "")
        return 0
    except (cfg.ConfigError, MailError, ClassifyError, OSError) as e:
        log.error("%s", e)
        state.set_meta("last_error", str(e))
        return 1
    except Exception as e:
        log.exception("Unexpected error")
        state.set_meta("last_error", repr(e))
        return 1


def cmd_tell(args) -> int:
    if args.text:
        cfg.add_preference(args.text)
    print("Claude follows these from the next run on:\n" + (cfg.preferences() or "(nothing yet)"))
    return 0


def cmd_review(args) -> int:
    state = open_state()
    waiting = state.senders(st.SUGGESTED)
    if not waiting:
        print("No suggestions waiting.")
    chosen = []
    for row in waiting:
        print(f"\n{row['name'] or row['address']} <{row['address']}>")
        print(f"  {row['received']} emails, {row['opened']} opened")
        answer = input("  Unsubscribe? [y]es / [n]ever ask again / [Enter] later / [q]uit: ").strip().lower()
        if answer == "q":
            break
        if answer == "y":
            chosen.append(row["address"])
        elif answer == "n":
            state.set_sender(row["address"], st.KEEP, detail="you said never")
    if chosen:
        config = cfg.load()
        password = cfg.get_password(config.email)
        with Mailbox.connect(config.email, password) as box:
            for address in chosen:
                status = unsubscribe_from(box, state, config, password, address)
                print(f"{address}: {status} ({state.sender(address)['detail']})")
    manual = state.senders(st.MANUAL)
    if manual:
        print("\nThese need you to open their page:")
        for row in manual:
            print(f"  {row['name'] or row['address']}: {row['detail']}")
    return 0


def cmd_archive(args) -> int:
    start_logging()
    config = cfg.load()
    with Mailbox.connect(config.email, cfg.get_password(config.email)) as box:
        count = archive_old(box, args.days, dry_run=args.dry_run, undo=args.undo)
    done = "would be " if args.dry_run else ""
    print(f"{count} emails {done}" + ("put back in the inbox" if args.undo else "archived"))
    return 0


def cmd_status(args) -> int:
    state = open_state()
    last = state.get_meta("last_success")
    print("Last full run:", time.strftime("%a %d %b %H:%M", time.localtime(float(last))) if last else "never")
    if state.get_meta("last_error"):
        print("Last problem:", state.get_meta("last_error"))
    print("Emails sorted:", state.db.execute("SELECT count(*) FROM sorted").fetchone()[0])
    for status, label in (
        (st.SUGGESTED, "Suggested to unsubscribe"),
        (st.UNSUBSCRIBED, "Unsubscribed"),
        (st.MANUAL, "Need you to open a page"),
        (st.FAILED, "Could not unsubscribe"),
        (st.KEEP, "Kept"),
    ):
        print(f"{label}: {len(state.senders(status))}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="email-sorter", description="Sorts Gmail with Claude.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup", help="save your Gmail sign-in").set_defaults(func=cmd_setup)
    run_parser = commands.add_parser("run", help="sort new mail if a run is due")
    run_parser.add_argument("--force", action="store_true", help="run even if one finished recently")
    run_parser.add_argument("--dry-run", action="store_true", help="show the sorting without changing Gmail")
    run_parser.set_defaults(func=cmd_run)
    tell_parser = commands.add_parser("tell", help="tell Claude how to sort something, or show what you told it")
    tell_parser.add_argument("text", nargs="?", help='in quotes, such as "Mail from my landlord is 1 Act now"')
    tell_parser.set_defaults(func=cmd_tell)
    commands.add_parser("review", help="answer the unsubscribe suggestions").set_defaults(func=cmd_review)
    archive_parser = commands.add_parser("archive", help="move old mail out of the inbox, without deleting it")
    archive_parser.add_argument("--days", type=int, default=21, help="archive mail older than this (default 21)")
    archive_parser.add_argument("--dry-run", action="store_true", help="only count")
    archive_parser.add_argument("--undo", action="store_true", help="put everything archived this way back")
    archive_parser.set_defaults(func=cmd_archive)
    commands.add_parser("status", help="show what has happened so far").set_defaults(func=cmd_status)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (cfg.ConfigError, MailError, ClassifyError) as e:
        print(e, file=sys.stderr)
        return 1
