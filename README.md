# Email Sorter

[![Tests](https://github.com/Haintrain/email-sorter/actions/workflows/test.yml/badge.svg)](https://github.com/Haintrain/email-sorter/actions/workflows/test.yml)

Sorts your Gmail by type and importance with an AI of your choice, and helps you unsubscribe from senders you never open.
It runs by itself on your Windows PC, or on a server: once a day, or as each email arrives.

- **Your categories.** Start with the built-in types and importance levels, or [write your own](#your-own-types-and-importance).
- **Your AI.** Use a Claude or ChatGPT plan, an API key for almost any service, or a model on your own PC.
  [See the choices](#choose-your-ai).
- **Your pace.** Sort once a day for the fewest tokens, or [as mail arrives](#sort-mail-as-it-arrives), with a daily limit.
- **A quieter inbox.** [Hide the types you choose](#hide-mail-until-you-want-it) until you want to see them.
- **Your decision.** It never deletes mail, and by default it asks before it unsubscribes from anything.

You use it from Gmail itself, on any device, through labels:

| Label | Meaning |
|---|---|
| `Priority/1 Act now` to `Priority/4 Noise` | how much the email matters |
| `Type/Jobs`, `Type/Money`, `Type/Orders`, `Type/Creators`, ... | what it is |
| `Unsubscribe/1 Suggested` | you never open this sender and there is no sign you use the service |
| `Unsubscribe/2 Do it` | put this on any email and the next run unsubscribes from its sender |
| `Unsubscribe/3 Never` | put this on an email to stop suggestions about its sender |

The types and importance levels are only a starting point: [make them your own](#your-own-types-and-importance).

Once you have read an `Act now` email, it moves to `Worth reading`. To keep a read email urgent, put `Act now` back on it
and take `Worth reading` off.

If a label is wrong, change it in Gmail. The next run learns from the change.

## How it is built

Python, with `keyring` as the only required dependency. Windows Task Scheduler or a container starts it, Gmail is reached over IMAP, and
the sorting is done by Claude, ChatGPT, any service with an OpenAI-compatible API, or a model on your own PC.

- **Email text is treated as hostile.** The AI reads it with no way to run commands, read files or go online, and
  any answer outside your lists of types and importances is dropped.
- **Unsubscribing is guarded.** Requests go out only if Gmail verified the sender, only over HTTPS, and never to an
  address inside the home network. Redirects are not followed.
- **Interrupted runs are safe to repeat.** Progress is saved email by email in SQLite, and a missed day is caught up.
- **It learns from you.** Labels you change in Gmail become examples for the next run.

| Code in `src/email_sorter/` | Does |
|---|---|
| `run.py` | the steps of a daily run |
| `watch.py` | staying connected and sorting mail as it arrives |
| `classify.py` | the prompt, and checking the answers |
| `ai.py` | the ways to reach an AI |
| `mailbox.py` | Gmail over IMAP: search, labels, parsing |
| `unsubscribe.py` | finding unused senders and unsubscribing |
| `state.py`, `config.py`, `cli.py` | memory between runs, settings and password, commands |

## Set it up (Windows, about 5 minutes)

You need Python 3.11 or newer, and one AI from [this table](#choose-your-ai). If Claude Code is installed, it is used
without asking.

Then:

1. Turn on [2-Step Verification](https://myaccount.google.com/security) if it is off, and create an
   [app password](https://myaccount.google.com/apppasswords).
2. In PowerShell:

   ```powershell
   git clone https://github.com/Haintrain/email-sorter
   cd email-sorter
   powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
   ```

   If Claude Code is not there, the script lets you choose an AI.

3. See what it would do, without changing anything:

   ```powershell
   .\.venv\Scripts\email-sorter run --dry-run
   ```

The install script also adds a Windows scheduled task. It starts 3 minutes after you sign in and every 4 hours after
that. New mail is sorted if the last full run was over 20 hours ago; the other starts only pick up your label changes and
clear `Act now` from mail you have read. If the PC was off for days, the next run catches up on
the last 14 days, up to 200 emails at a time.

## Sort mail as it arrives

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1 -OnArrival
```

The app then keeps running while you are signed in, and labels new mail within a minute or two. It picks up again by itself
after sleep or a lost connection, and still does the daily run. Run the script without `-OnArrival` to go back to once a day.

**It uses more tokens**, because every question to the AI repeats the instructions:

| | Tokens per email, roughly |
|---|---|
| Once a day, 25 emails at a time | 400 |
| On arrival, one email at a time | 1,600 |

Measured with Claude Sonnet through Claude Code. `email-sorter status` shows what you really use. Under `[watch]` in the settings, `daily_tokens` is the
most to use in 24 hours (100,000 to begin with). After that, new mail waits for the daily run. A higher `every_minutes` sorts
more emails per question, which costs less.

To have mail sorted while your PC is off, [run it on a server](docs/HOSTING.md). It works with any of the AIs below except
a ChatGPT plan.

## Hide mail until you want it

```
email-sorter hide "4 Noise" "3 Low" Promotions
```

Mail with any of these types or importance levels leaves the inbox when it is sorted. Nothing is deleted: click the label in
Gmail to see it, and it still shows up in search. `Act now` mail always stays in the inbox. If you move an email back, it
stays there. Each use replaces the earlier choice, and `email-sorter hide --undo` puts everything back.

## Choose your AI

Run `.\.venv\Scripts\email-sorter ai` at any time. It asks a few questions, tries your choice on a made-up email, and saves it only
if that works.

| You have | Choose | What it needs |
|---|---|---|
| A paid Claude plan | 1 | The [Claude Code command line](https://code.claude.com/docs/en/setup), signed in with `claude auth login`. Counts towards your plan, no separate bill |
| A ChatGPT plan that includes Codex | 2 | The [Codex command line](https://developers.openai.com/codex/cli/), signed in with `codex login`. Counts towards your plan |
| An API key for OpenAI, Gemini, OpenRouter or another service | 3 | The service's OpenAI-compatible address, a model name and the key. Billed by the service |
| A Claude API key | 4 | `.\.venv\Scripts\pip install -e ".[api]"` |
| A model in Ollama | 5 | Ollama running, and the model already downloaded |
| A model in LM Studio, Jan or another app | 6 | The app's local server turned on |

**About desktop apps:** the Claude and ChatGPT desktop apps cannot take work from another program. Their command lines can,
and use the same plan. Apps for local models, such as LM Studio, can be used directly.

**Local models** keep your email text on your PC and cost nothing, but sort less reliably than the large ones and need the
app to be running. They get 5 emails at a time. In LM Studio, give the model a context length of 8192 or more.

Keys are saved in Windows Credential Manager, never in the settings file. Each belongs to one server address. You can also
set `EMAIL_SORTER_API_KEY`. Plain `http://` addresses are accepted only on your PC or home network.

## Your own types and importance

`email-sorter edit` opens the settings with both lists at the end. Each line is a name and, for the AI, what belongs there:

```toml
[types]
"Work" = "anything from my employer or about my shifts"
"Kids & school" = "school, clubs, and other parents"
"Everything else" = "none of the above"

[importance]
"1 Today" = "I have to do something about it today"
"2 This week" = "needs an answer, but not today"
"3 Whenever" = "fine to skim or skip"
"4 Junk" = "marketing I would not miss"
```

- You need at least 2 types and 3 importance levels. Your lists replace the built-in ones.
- The order of importance counts: mail you have read moves from the first level to the second, and `archive_noise` acts on
  the last. Set `read_clears_urgent = false` if your second level is not for read mail.
- New names apply to new mail. To rename one and keep its old mail, rename the label in Gmail too. Labels you drop stay in
  Gmail until you delete them there.

## Commands

```
email-sorter run --force     sort now
email-sorter run --dry-run   show the sorting, change nothing
email-sorter watch           stay running and sort mail as it arrives
email-sorter hide ...        keep some types or importance levels out of the inbox (--undo puts mail back)
email-sorter tell "..."      say how to sort something, in your own words
email-sorter ai              choose which AI does the sorting (--test tries the current one)
email-sorter edit            change the types, importance levels and other settings
email-sorter review          go through the unsubscribe suggestions one by one
email-sorter archive --days 21   move older mail out of the inbox (--dry-run counts, --undo puts it back)
email-sorter status          last run, last problem, tokens used, totals
```

Settings are in `%LOCALAPPDATA%\email-sorter\config.toml`. [config.example.toml](config.example.toml) lists them all.
What you `tell` it is in
`preferences.txt` next to them, one line each. To remove the schedule: `.\scripts\install.ps1 -Uninstall`.

## What it can and cannot do

- **It never deletes mail.** By default it only adds labels. `archive` moves old mail to All Mail and labels it
  `Archived by Email Sorter`. `hide` keeps the kinds of mail you choose out of the inbox.
- **Unsubscribing waits for your yes.** `mode = "auto"` under `[unsubscribe]` removes that step.
- It unsubscribes by the sender's one-click link, or by sending their unsubscribe address an email from you. If a sender
  offers only a web page, `email-sorter review` lists the link for you to open.
- "Never open" means Gmail still shows the emails as unread. Emails you only read in the notification count as unopened.
- It does not close accounts.

## Privacy

For each new email, the sender, subject and first 500 characters go to the AI you chose, along with
what you told it and the sender and subject of up to 30 emails whose labels you corrected. With a model on your own PC, none
of that leaves it. Passwords and API keys are kept in Windows Credential Manager, and the app's memory is one file next to the settings.

An app password gives full access to your mailbox. You can
[revoke it](https://myaccount.google.com/apppasswords) at any time.

## Develop

```
pip install -e ".[api,dev]"
pytest
```

The design and what comes next are in [docs/PLAN.md](docs/PLAN.md).
