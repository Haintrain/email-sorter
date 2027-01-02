"""email-sorter open | app | setup | ai | allow | edit | run | watch | pause | resume | tell | hide | review | archive | status | export | import"""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import signal
import subprocess
import sys
import time
from logging.handlers import RotatingFileHandler

from . import app, backup, classify, layer
from . import config as cfg
from . import state as st
from .contract import AIError, MailError, MailRefused, is_local
from .run import archive_old, full_run_due, is_due, over_limit, run, tidy, unhide, unsubscribe_from
from .state import State
from .watch import watch

log = logging.getLogger("email_sorter")


def open_state() -> State:
    return State(cfg.data_dir() / "state.db")


def start_logging() -> None:
    log.setLevel(logging.INFO)
    file = RotatingFileHandler(cfg.data_dir() / "email-sorter.log", maxBytes=500_000, backupCount=2, encoding="utf-8")
    file.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(file)
    if sys.stdout:  # there is none under pythonw, which the scheduled task uses
        log.addHandler(logging.StreamHandler(sys.stdout))


def cmd_setup(args) -> int:
    path = cfg.settings_file()
    if path.exists():
        address = cfg.load().email
        print(f"Keeping your settings in {path}")
        try:
            with layer.connect_mail(address, cfg.get_password(address)):
                print("Your saved Gmail sign-in still works.")
                return 0
        except (cfg.ConfigError, MailError):
            pass  # ask for a new password below
    else:
        address = input("Your Gmail address: ").strip()
        about = input("What matters to you in your inbox? One line, or leave empty: ").strip()
    print("Make an app password at https://myaccount.google.com/apppasswords (needs 2-Step Verification).")
    password = getpass.getpass("Paste the 16-letter app password (it stays hidden): ").replace(" ", "")
    with layer.connect_mail(address, password):
        print("Signed in to Gmail.")
    cfg.set_password(address, password)
    open_state().set_meta("mail_refused", "")
    if not path.exists():
        path.write_text(f"email = {cfg.toml(address)}\nabout_me = {cfg.toml(about)}\n\n[modules]\nallowed = []\n", encoding="utf-8")
        print(f"Settings saved in {path}. Change them with: email-sorter edit")
    cfg.write_settings(layer.allow_mail(cfg.read_settings()))
    print("Next, choose the AI that sorts your mail:  email-sorter ai")
    print("Then try it without changing anything:  email-sorter run --dry-run")
    return 0


ADDRESSES = """Address of the service, up to and including its version part. For example:
  OpenAI      https://api.openai.com/v1
  Gemini      https://generativelanguage.googleapis.com/v1beta/openai
  OpenRouter  https://openrouter.ai/api/v1"""


def try_ai(config: cfg.Config, key: str | None = None) -> None:
    """Sort one made-up email. Raises if that does not work."""
    print("Trying it with a made-up email. A local model can take a few minutes the first time...")
    type_, importance = classify.try_ai(config.ai, config.categories, layer.connect_ai(config.ai, key))
    print(f"It works. A bill due tomorrow was sorted as: {type_}, {importance}")


def choose_ai() -> tuple[cfg.AIConfig, str | None]:
    choices = layer.ai_choices()
    for number, choice in enumerate(choices, 1):
        print(f"  {number}. {choice['title']}. {choice['about']}")
    answer = input("Which one? ").strip()
    if answer not in [str(n) for n in range(1, len(choices) + 1)]:
        raise cfg.ConfigError("Nothing changed.")
    choice = choices[int(answer) - 1]
    chosen, key = cfg.AIConfig(backend=choice["backend"]), None
    if "url" in choice["uses"]:
        if choice["url"]:
            address = input(f"Address, or Enter for {choice['url']}: ").strip() or choice["url"]
        else:
            print(ADDRESSES)
            address = input("Address: ")
        chosen.base_url = cfg.clean_url(address)
        if is_local(chosen.base_url):
            chosen.batch_size = 5  # small models lose track of long lists
    if "key" in choice["uses"]:
        empty = "keep the saved one" if cfg.ai_key(layer.ai_server(chosen)) else "use none"
        key = getpass.getpass(f"Paste the API key, or Enter to {empty} (it stays hidden): ").strip() or None
    if "model" in choice["requires"]:
        models = layer.ai_models(chosen, key)
        if 0 < len(models) <= 40:
            print("Models there: " + ", ".join(models))
        chosen.model = input("Model name: ").strip()
        if not chosen.model:
            raise cfg.ConfigError("A model name is needed. Nothing changed.")
    else:
        chosen.model = input("Model name, or Enter for the usual one: ").strip()
    return chosen, key


def cmd_ai(args) -> int:
    config = cfg.load()
    if args.test:
        try_ai(config)
        return 0
    cfg.check_writable()
    if args.off:
        cfg.write_settings(cfg.with_ai(cfg.read_settings(), cfg.AIConfig(backend=layer.OFF)))
        print("Sorting by AI is off. Everything else keeps working. To choose an AI again: email-sorter ai")
        return 0
    config.ai, key = choose_ai()
    try_ai(config, key)
    about = layer.modules()[config.ai.backend]
    print(f"From now on it would get {about.gets}.\nThat goes to: {config.ai.base_url or about.goes_to}.")
    if input("Allow this? [y]es / [n]o: ").strip().lower() not in ("y", "yes"):
        raise cfg.ConfigError("Nothing changed.")
    text = layer.with_permission(cfg.with_ai(cfg.read_settings(), config.ai), config.ai.backend, True)
    if key:
        cfg.set_ai_key(layer.ai_server(config.ai), key)
    cfg.write_settings(text)
    open_state().set_meta("ai_refused", "")
    print("Saved. The next run uses it.")
    return 0


def cmd_allow(args) -> int:
    if args.name:
        cfg.write_settings(layer.with_permission(cfg.read_settings(), args.name, not args.undo))
    answer = layer.describe(cfg.load())
    for row in answer["modules"]:
        print(f"[{'x' if row['allowed'] else ' '}] {row['name']}: {row['title']}\n      gets {row['gets']}\n      goes to {row['goes_to']}")
    for row in answer["broken"]:
        print(f"[!] {row['name']} does not work: {row['problem']}")
    return 0


def cmd_export(args) -> int:
    with open(args.file, "xb") as file:  # never over a file that is there
        file.write(backup.export())
    print(f"Saved in {args.file}. It holds your settings and what the app knows about your mail, so keep it private. Passwords are not in it.")
    return 0


def cmd_import(args) -> int:
    with open(args.file, "rb") as file:
        kept = backup.restore(file.read())
    print(f"Done. What was there before is in {kept}.\nSorting is paused, in case another computer still does it: press Resume in the control panel, or run: email-sorter resume")
    return 0


def cmd_edit(args) -> int:
    cfg.check_writable()
    path, before = cfg.settings_file(), cfg.read_settings()
    try:
        text = cfg.with_categories(before)
        if text != before:
            path.write_text(text, encoding="utf-8")
    except cfg.ConfigError as e:
        print(f"There is a mistake to fix: {e}")
    editor = os.environ.get("EDITOR") or ("notepad" if os.name == "nt" else "nano")
    print(f"Opening {path}. Save and close it when you are done.")
    subprocess.run([editor, str(path)], check=False)
    try:
        config = cfg.load()
    except cfg.ConfigError as e:
        raise cfg.ConfigError(f"{e}\nNothing is sorted until this is fixed. Run: email-sorter edit") from e
    print("Types: " + ", ".join(config.categories.types))
    print("Importance: " + ", ".join(config.categories.importance))
    print("The settings are fine. New mail is sorted this way from the next run on.")
    return 0


def cmd_run(args) -> int:
    start_logging()
    state, asked = open_state(), args.force or args.dry_run
    if state.is_paused() and not asked:
        log.info("Sorting is paused, so nothing was done. To go on: email-sorter resume")
        return 0
    try:
        config = cfg.load()
        full = asked or full_run_due(state, config)
        if not full and is_due(state, config.run.min_hours_between_runs):
            why = "The AI refused earlier" if state.get_meta("ai_refused") else "Daily token limit reached"
            log.info("%s, so new emails wait for the daily run", why)
        refused = state.get_meta("mail_refused")
        if refused and not asked:
            raise MailError(f"{refused}\nTo try again: email-sorter run --force")
        with layer.open_mail(config) as box:
            state.set_meta("mail_refused", "")
            if args.force:
                state.set_meta("ai_refused", "")  # the user wants it tried again
            if full:
                run(box, state, config, dry_run=args.dry_run)
            else:
                tidy(box, state, config)
        state.set_meta("last_error", "")
        return 0
    except MailRefused as e:
        log.error("%s", e)
        state.set_meta("last_error", str(e))
        state.set_meta("mail_refused", str(e))
        return 1
    except (cfg.ConfigError, MailError, AIError, OSError) as e:
        log.error("%s", e)
        state.set_meta("last_error", str(e))
        return 1
    except Exception as e:
        log.exception("Unexpected error")
        state.set_meta("last_error", repr(e))
        return 1


def cmd_pause(args) -> int:
    open_state().set_paused(True)
    print("Sorting is paused. To go on: email-sorter resume")
    return 0


def cmd_resume(args) -> int:
    open_state().set_paused(False)
    print("Sorting goes on the next time the app looks for mail, or at the next scheduled run.")
    return 0


def cmd_watch(args) -> int:
    start_logging()
    config = cfg.load()  # a missing password or broken settings at the start need a person, not another try
    cfg.get_password(config.email)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # how servers ask a program to stop
    try:
        watch(open_state())
    except KeyboardInterrupt:
        print("Stopped.")
    return 0


def cmd_app(args) -> int:
    start_logging()
    try:
        return app.serve()
    except (cfg.ConfigError, MailError, AIError, OSError) as e:
        log.error("%s", e)  # the scheduled task has no window, so the log is the only place to see it
        return 1


def cmd_open(args) -> int:
    try:
        app.open_panel()
    except (cfg.ConfigError, OSError) as e:
        if sys.stderr or os.name != "nt":
            raise
        import ctypes  # started from the Start menu, so there is no window to print in

        ctypes.windll.user32.MessageBoxW(None, str(e), "Email Sorter", 0x10)
        return 1
    return 0


def cmd_hide(args) -> int:
    config = cfg.load()
    if args.undo:
        cfg.write_settings(cfg.with_hide(cfg.read_settings(), []))
        with layer.open_mail(config) as box:
            print(f"Nothing is hidden any more. {unhide(box, open_state())} emails are back in the inbox.")
        if config.run.archive_noise:
            print(f"archive_noise = true in the settings still hides {config.categories.noise!r}.")
        return 0
    if args.names:
        cfg.write_settings(cfg.with_hide(cfg.read_settings(), args.names))
        config = cfg.load()
    if not config.hidden:
        print('Nothing is hidden. For example: email-sorter hide "4 Noise" Promotions')
        return 0
    print("Kept out of the inbox from the next run on: " + ", ".join(sorted(config.hidden)))
    print(f"To see them, click the label in Gmail. Mail that is {config.categories.urgent!r} always stays in the inbox.")
    return 0


def cmd_tell(args) -> int:
    if args.text:
        cfg.add_preference(args.text)
    print("The AI follows these from the next run on:\n" + (cfg.preferences() or "(nothing yet)"))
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
        with layer.open_mail(config) as box:
            for address in chosen:
                status = unsubscribe_from(box, state, config, address)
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
    with layer.open_mail(config) as box:
        count = archive_old(box, args.days, dry_run=args.dry_run, undo=args.undo)
    done = "would be " if args.dry_run else ""
    print(f"{count} emails {done}" + ("put back in the inbox" if args.undo else "archived"))
    return 0


def cmd_status(args) -> int:
    state = open_state()
    last = state.get_meta("last_success")
    print("Last full run:", time.strftime("%a %d %b %H:%M", time.localtime(float(last))) if last else "never")
    if state.is_paused():
        print("Sorting is paused. To go on: email-sorter resume")
    if state.get_meta("last_error"):
        print("Last problem:", state.get_meta("last_error"))
    if state.get_meta("ai_refused"):
        print("The AI refused, and is asked again at the next daily run:", state.get_meta("ai_refused"))
    print("Emails sorted:", state.db.execute("SELECT count(*) FROM sorted").fetchone()[0])
    for days, label in ((1, "24 hours"), (30, "30 days")):
        emails, tokens = state.usage(days)
        average = f", about {tokens // emails:,} per email" if emails else ""
        print(f"AI use in the last {label}: {tokens:,} tokens for {emails} emails{average}")
    try:
        if layer.ai_problem(cfg.load()):
            print(layer.ai_problem(cfg.load()))
        if over_limit(state, cfg.load()):
            print("The daily token limit is reached: new mail waits for the daily run.")
    except cfg.ConfigError as e:
        print("Problem with the settings:", e)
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
    for stream in (sys.stdout, sys.stderr):
        if stream:  # Windows cannot write every emoji to a file or an old console: show a ? instead of failing
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="email-sorter", description="Sorts Gmail by type and importance with an AI of your choice, and helps you unsubscribe.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("open", help="open the control panel, and start the app if needed").set_defaults(func=cmd_open)
    commands.add_parser("app", help="stay running: sort mail and serve the control panel").set_defaults(func=cmd_app)
    commands.add_parser("setup", help="save your Gmail sign-in").set_defaults(func=cmd_setup)
    ai_parser = commands.add_parser("ai", help="choose which AI does the sorting, and try it")
    ai_parser.add_argument("--test", action="store_true", help="only try the current one")
    ai_parser.add_argument("--off", action="store_true", help="sort nothing, and keep the rest going")
    ai_parser.set_defaults(func=cmd_ai)
    allow_parser = commands.add_parser("allow", help="show what each module gets and where it goes, and allow one")
    allow_parser.add_argument("name", nargs="?", help="the module, such as one-click")
    allow_parser.add_argument("--undo", action="store_true", help="take the permission back")
    allow_parser.set_defaults(func=cmd_allow)
    export_parser = commands.add_parser("export", help="save the settings and memory in one file, without passwords")
    export_parser.add_argument("file", help="a new zip file")
    export_parser.set_defaults(func=cmd_export)
    import_parser = commands.add_parser("import", help="replace the settings and memory with an exported file")
    import_parser.add_argument("file", help="the exported zip file")
    import_parser.set_defaults(func=cmd_import)
    commands.add_parser("edit", help="change the types, importance levels and settings").set_defaults(func=cmd_edit)
    run_parser = commands.add_parser("run", help="sort new mail if a run is due")
    run_parser.add_argument("--force", action="store_true", help="run even if one finished recently")
    run_parser.add_argument("--dry-run", action="store_true", help="show the sorting without changing Gmail")
    run_parser.set_defaults(func=cmd_run)
    commands.add_parser("watch", help="stay running and sort mail as it arrives").set_defaults(func=cmd_watch)
    commands.add_parser("pause", help="stop sorting until you resume").set_defaults(func=cmd_pause)
    commands.add_parser("resume", help="go on sorting after a pause or an import").set_defaults(func=cmd_resume)
    hide_parser = commands.add_parser("hide", help="keep some types or importance levels out of the inbox")
    hide_parser.add_argument("names", nargs="*", help='such as "4 Noise" Promotions. Replaces the earlier choice')
    hide_parser.add_argument("--undo", action="store_true", help="hide nothing, and put hidden mail back in the inbox")
    hide_parser.set_defaults(func=cmd_hide)
    tell_parser = commands.add_parser("tell", help="tell the AI how to sort something, or show what you told it")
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
    except (cfg.ConfigError, MailError, AIError, OSError) as e:
        print(e, file=sys.stderr)
        return 1
