# Email Sorter

[![Tests](https://github.com/Haintrain/email-sorter/actions/workflows/test.yml/badge.svg)](https://github.com/Haintrain/email-sorter/actions/workflows/test.yml)

Sorts your Gmail by type and importance with an AI of your choice, and helps you unsubscribe from senders you never open.
It runs by itself as each email arrives, or once a day. On a Windows PC you use it through a control panel in your browser,
so there are no commands to learn. It can also [run on a server](docs/HOSTING.md), without the panel, to sort mail while your PC is off.

![Sample data in the control panel: new mail by importance, each with its type](docs/panel-mail.png)

_Sample data: the senders and emails in this picture are made up._

- **Your categories.** Start with the built-in types and importance levels, or [write your own](#your-own-types-and-importance).
- **Your AI.** Use a Claude or ChatGPT plan, an API key for almost any service, or a model on your own PC.
  [See the choices](#choose-your-ai).
- **Your pace.** Sort once a day for the fewest tokens, or [as mail arrives](#sort-mail-as-it-arrives), with a daily limit.
  [See what runs by itself, and when](#scheduled-runs).
- **A quieter inbox.** [Hide the types you choose](#hide-mail-until-you-want-it) until you want to see them.
- **New mail at a glance.** The [control panel](#the-control-panel) lists what you have not opened yet, most important
  first, with a one-line summary of each, so you often need not open it.
- **Statistics, for fun.** How long you take to open mail, who never gets read, and when mail arrives. With a list of old
  promotions, also your [worst junk senders of all time](#all-time-junk-mail).
- **Your decision.** It never deletes mail, and by default it asks before it unsubscribes from anything.

Everything is also in Gmail itself, on any device, as labels:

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
  any type or importance outside your lists is dropped. Its summaries are only ever shown as text.
- **Unsubscribing is guarded.** Requests go out only if Gmail verified the sender, only over HTTPS, and never to an
  address inside the home network. Redirects are not followed.
- **The control panel is closed to everyone else.** It listens on this PC only, and lets in only a browser that the app opened.
  Requests from other websites are refused. Subjects and sender names are only ever shown as text, never as part of the page.
- **It takes no for an answer.** If Gmail refuses the sign-in, the app waits for you, and tries once when it is started again. If an AI refuses, such as at a usage limit, new mail
  waits. When the AI's service says when its limit ends, the app tries once more after that. Otherwise, or if that try is refused too,
  it waits for the next daily run. *Sort now* or `email-sorter run --force` tries at once.
- **Interrupted runs are safe to repeat.** Progress is saved email by email in SQLite, and a missed day is caught up.
- **It learns from you.** Labels you change in Gmail become examples for the next run.

| Code in `src/email_sorter/` | Does |
|---|---|
| `run.py` | the steps of a daily run |
| `watch.py` | staying connected and sorting mail as it arrives |
| `app.py` | the background program: `watch.py` and the control panel together |
| `panel.py`, `web/` | the control panel: a small web server, and its pages in plain JavaScript |
| `stats.py` | the statistics |
| `junk.py` | the look back at old junk mail |
| `classify.py` | the prompt, and checking the answers |
| `modules/` | Gmail, each AI, one-click unsubscribing and the junk list: one file each |
| `layer.py`, `contract.py` | the only way between the app and its modules, and the formats they share |
| `unsubscribe.py` | finding unused senders and unsubscribing |
| `state.py`, `config.py`, `cli.py` | memory between runs, settings and password, commands |
| `backup.py` | export and import |

### Modules

Every connection to the outside is a module, and the app reaches it only through the layer:

```python
ask = layer.ask_ai(config)      # stops with an explanation if the AI is off, missing or not allowed
reply = ask(prompt, schema)
```

- **To add one,** put a file in `modules/`. It is found by itself, and appears in the control panel.
- **To remove one,** delete its file. What it brought in stays, and everything else keeps working.
- **The rules:** it gets nothing until you allow it, never sees another module's key, and stops when a service says no.
- **To connect a new frontend,** such as another screen or command, follow [these steps](docs/MODULES.md#connecting-a-frontend).
  It uses the app's own functions, never the database or a module directly.

[docs/MODULES.md](docs/MODULES.md) has the details and a complete example.

## Set it up (Windows, about 5 minutes)

You need [Python](https://www.python.org/downloads/) 3.11 or newer, and one AI from [this table](#choose-your-ai).

1. [Download the app](https://github.com/Haintrain/email-sorter/archive/refs/heads/main.zip) and unzip it to a folder that can
   stay where it is, or clone this repository.
2. Double-click **Install**. Windows may warn that it does not know the publisher: choose *More info*, then *Run anyway*.
3. The control panel opens and takes you through the rest: connect Gmail, choose an AI, say what matters to you, and see a
   preview. Nothing changes in Gmail until you press *Start sorting*.

After that, Email Sorter is in your Start menu and [runs by itself](#scheduled-runs) in the background. If
the PC was off for days, it catches up on the last 14 days, up to 200 emails a day.

To update, replace the files (or `git pull`) and double-click **Install** again. Your settings stay, and the app's memory is copied
to the `backups` folder next to it before an update changes it. **Uninstall** stops it and removes it from
the Start menu.

## The control panel

- **New mail:** what you have not opened yet from the last 14 days, most important first, each with a one-line summary by the AI.
  Click an email to open it in Gmail. If its
  type or importance is wrong, change it right there, which teaches the AI.
- **Unsubscribe:** the suggestions, each with *Keep* and *Unsubscribe*.
- **Statistics:** see below.
- **All-time junk mail:** a look back at [old promotions](#all-time-junk-mail), if you have a list of them.
- **How mail is sorted:** types, importance levels, what to hide, and rules in your own words. Renaming one renames its Gmail label too.
- **Activity:** what was sorted, tokens used, and any problems. *Pause* and *Sort now* are always at the bottom left.
- **Settings:** once a day or as mail arrives, the daily token limit, the AI, the Gmail sign-in, [what each part may do](#what-each-part-may-do),
  and [export and import](#move-to-another-computer).

![Sample data in the statistics: emails per week, share opened, and typical time to open](docs/panel-statistics.png)

_Sample data: the numbers in this picture come from made-up mail._

Gmail does not say when an email is opened. The app notices it within about a minute while it is running, so opening times start from the day you
install it, and emails opened while the PC was off are left out. Marking as read counts as opening.

The address only works on the PC itself, in a browser the app has opened. Chrome and Edge can install the page as an app
with a window of its own.

To try the panel with made-up mail: `pip install -e .`, then `python tests/demo.py`.

### All-time junk mail

Just for fun: the worst senders ever, emails per year, the worst day, and the longest run of days with junk. The page appears when there is
a list in the [data folder](#change-the-data-folder-or-the-port), next to the settings. The app does not make this list. It can be any CSV file with these
columns, one line per email:

```
message_id,received,sender,sender_name
18f2a,2021-03-05 09:30:00,hello@shop.example,Example Shop
```

`received` is local time, and `sender_name` may be empty. The page describes them as promotions you never opened that were over a year old, so
list only those. Several files are added together, and an email in two of them counts once. The files are only read. Remove them and the page
goes away. Nothing in them affects the statistics or the unsubscribe suggestions.

One sender is one website, whatever the address: `news@mail.shop.example` and `deals@shop.example` are the same. Two websites
count as one if the same sender name wrote at least 5 times from each, which finds most companies that were renamed. Addresses at personal
mail providers, such as Gmail, stay separate. Companies that send from the website of a shared mailing service count as one.

## Sort mail as it arrives

This is how it starts out. It picks up again by itself after sleep or a lost connection. [Scheduled runs](#scheduled-runs) has the times, and how
to change it to once a day only.

**It uses more tokens**, because every question to the AI repeats the instructions:

| | Tokens per email, roughly |
|---|---|
| Once a day, 25 emails at a time | 450 |
| On arrival, one email at a time | 1,750 |

Measured with Claude Sonnet through Claude Code. *Activity* shows what you really use. *Settings* has the
most to use in 24 hours (100,000 to begin with). After that, new mail waits for the daily run, which always goes ahead. A higher `every_minutes` sorts
more emails per question, which costs less.

To have mail sorted while your PC is off, [run it on a server](docs/HOSTING.md). It works with any of the AIs below except
a ChatGPT plan.

## Scheduled runs

Waking the app and deciding whether to sort are separate. Something outside starts the app. The app then checks its own settings and when it
last ran. The last row is only about this project's code on GitHub.

| What runs | Default time | Set up in | Change, pause or remove it | Last run or problem |
|---|---|---|---|---|
| **Daily full run:** sorts everything new, learns from labels you changed, and suggests senders to unsubscribe from | 20 hours after the last one finished, so about once a day. A missed or failed run is caught up. Also once after an AI limit ends, if the service said when | The app, as `min_hours_between_runs` under `[run]` | Change it with the [command](#commands) `email-sorter edit`. *Pause* in the control panel, or `email-sorter pause`, stops it until you press *Resume* or use `email-sorter resume` | *Activity* in the control panel, or `email-sorter status` |
| **Sorting as mail arrives** | On. Looks for new mail about every minute | The app, as `on_arrival` and `every_minutes` under `[watch]` | *Settings* in the control panel turns it on or off. Change the minutes with `email-sorter edit`. *Pause* stops it too | The same |
| **Starting the app on Windows,** which does nothing if it is already running | A minute after you sign in, then every hour | Windows Task Scheduler, as `Email Sorter`, made by **Install** | Leave it as it is, and use *Pause* to stop sorting. **Uninstall** removes it | `email-sorter.log` in the [data folder](#change-the-data-folder-or-the-port) |
| **On a server, all the time,** instead of on a PC | The same as the first two rows | The container, with the command `email-sorter watch`. [How to set it up](docs/HOSTING.md) | Change `config.toml` and restart the container. Pause it with `email-sorter pause` in the container. Delete the container to remove it | `email-sorter status` in the container, or the host's log |
| **On a server, on a schedule,** instead of on a PC | You choose, such as every hour | The host's own schedule, with the command `email-sorter run`. [How to set it up](docs/HOSTING.md#on-a-schedule-instead) | Change or remove it at the host. Pause it there, or with `email-sorter pause` | The same |
| **Checking for a new version of Rule Check,** the check on this project's pull requests. It offers one in a pull request, and never touches the app or your mail | Once a month | Dependabot on GitHub, in `.github/dependabot.yml`. A copy of this repository on your PC does not run it | Change `interval` in that file. Pause it with `open-pull-requests-limit: 0` there, or delete the file to remove it | The *Dependabot* tab in the repository's dependency graph on GitHub, and its pull requests |

- **Installing again or updating** keeps your settings and the pause. It makes the Windows task again, so a change made in Task Scheduler is lost.
- **While paused,** the app still looks at which emails you opened, for the statistics. It sorts nothing until you resume or press *Sort now*.
  `email-sorter run` stops straight away.
- **While it stays running,** it also checks for labels you changed and mail you have read every 15 minutes. That uses no AI, and the time is fixed.

## Hide mail until you want it

Tick *Hide* next to a type or importance level under *How mail is sorted*.

Mail with any of the hidden types or importance levels leaves the inbox when it is sorted. Nothing is deleted: click the label in
Gmail to see it, and it still shows up in search. `Act now` mail always stays in the inbox. If you move an email back, it
stays there. Untick *Hide* and its mail comes back.

## What each part may do

*Settings* lists every connection, what it gets and where that goes. Nothing is allowed until you say so, and *Take back* ends
it at any time. Connecting Gmail allows the mailbox, saving an AI allows that AI, and the rest asks when it is first needed.

If you update from a version before 0.7, what you already used stays allowed.

## Move to another computer

*Export* under *Settings* saves your settings, your rules and what the app learned in one file. *Import* on the other computer
puts them there. Passwords and keys are not in the file, so connect Gmail and your AI again. Sorting is paused after an import:
uninstall the app on the old computer, then press *Resume*. On a server, use `email-sorter resume`. Importing keeps a copy of what was there before.

The file names who writes to you, so keep it private.

## Change the data folder or the port

The settings, the app's memory, its log and the `backups` folder are all in one data folder. Most people never need to change it or the port.
Both are environment variables, not lines in the settings file:

| Variable | What it sets | Without it |
|---|---|---|
| `EMAIL_SORTER_HOME` | The data folder, as a full path | `%LOCALAPPDATA%\email-sorter`, or `~/.local/share/email-sorter` on Linux and macOS |
| `EMAIL_SORTER_PORT` | The port, a number that the control panel's address uses on this PC. Change it if another program has the same one | `47615` |

1. In the Start menu, search for *environment variables* and open *Edit environment variables for your account*.
2. Press *New*, and type the name and the value.
3. Sign out of Windows and back in, so that the app restarts with the new value.

A new data folder starts empty. To keep what you have, first run **Uninstall** and copy everything from the old folder to the new
one. Then follow the steps above, and run **Install**.

If the app cannot use the folder or the port, opening it from the Start menu shows a message. The reason is also in
`email-sorter.log` in the data folder, unless that folder is the problem.

## Choose your AI

Choose under *Settings* at any time. Your choice is tried on a made-up email, and saved only if that works.

| You have | What it needs |
|---|---|
| A paid Claude plan | The [Claude Code command line](https://code.claude.com/docs/en/setup), signed in with `claude auth login`. Counts towards your plan, no separate bill |
| A ChatGPT plan that includes Codex | The [Codex command line](https://developers.openai.com/codex/cli/), signed in with `codex login`. Counts towards your plan |
| An API key for OpenAI, Gemini, OpenRouter or another service | The service's OpenAI-compatible address, a model name and the key. Billed by the service |
| A Claude API key | Nothing else |
| A model in Ollama | Ollama running, and the model already downloaded |
| A model in LM Studio, Jan or another app | The app's local server turned on |
| No AI | Nothing. New mail, unsubscribe suggestions and statistics work, but nothing is sorted |

**About desktop apps:** the Claude and ChatGPT desktop apps cannot take work from another program. Their command lines can,
and use the same plan. Apps for local models, such as LM Studio, can be used directly.

**Local models** keep your email text on your PC and cost nothing, but sort less reliably than the large ones and need the
app to be running. They get 5 emails at a time. In LM Studio, give the model a context length of 8192 or more.

Keys are saved in Windows Credential Manager, never in the settings file. Each belongs to one server address. You can also
set `EMAIL_SORTER_API_KEY`. Plain `http://` addresses are accepted only on your PC or home network.

## Your own types and importance

*How mail is sorted* in the control panel has both lists. Each line is a name and, for the AI, what belongs there. In the settings file they look like this:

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
- Renaming one in the control panel takes its old mail along. Labels you drop stay in
  Gmail until you delete them there.

## Commands

Most things also work as a command, for servers and scripts. On Windows they are in `.venv\Scripts`.

```
email-sorter open            open the control panel
email-sorter app             stay running: sort mail and serve the control panel
email-sorter run --force     sort now
email-sorter run --dry-run   show the sorting, change nothing
email-sorter watch           stay running and sort mail as it arrives
email-sorter pause           stop sorting, also on a server
email-sorter resume          go on sorting after a pause or an import
email-sorter hide ...        keep some types or importance levels out of the inbox (--undo puts mail back)
email-sorter tell "..."      say how to sort something, in your own words
email-sorter ai              choose which AI does the sorting (--test tries the current one)
email-sorter allow           show what each part may do (a name allows it, --undo takes it back)
email-sorter export FILE     save settings and memory in one file, without passwords
email-sorter import FILE     replace settings and memory with an exported file
email-sorter edit            change the types, importance levels and other settings
email-sorter review          go through the unsubscribe suggestions one by one
email-sorter archive --days 21   move older mail out of the inbox (--dry-run counts, --undo puts it back)
email-sorter status          last run, last problem, tokens used, totals
```

Settings are in `config.toml` in the [data folder](#change-the-data-folder-or-the-port). [config.example.toml](config.example.toml) lists them all.
What you `tell` it is in
`preferences.txt` next to them, one line each. 

## What it can and cannot do

- **It never deletes mail.** By default it only adds labels. `archive` moves old mail to All Mail and labels it
  `Archived by Email Sorter`. `hide` keeps the kinds of mail you choose out of the inbox.
- **Unsubscribing waits for your yes.** `mode = "auto"` under `[unsubscribe]` removes that step.
- It unsubscribes by the sender's one-click link, or by sending their unsubscribe address an email from you. If a sender
  offers only a web page, *Unsubscribe* lists the link for you to open.
- It unsubscribes from at most 50 senders in 24 hours, one at a time with a few seconds in between. `daily_limit` changes that.
- "Never open" means Gmail still shows the emails as unread. Emails you only read in the notification count as unopened.
- It does not close accounts.

## Privacy

For each new email, the sender, subject and first 500 characters go to the AI you chose, along with
what you told it and the sender and subject of up to 30 emails whose labels you corrected. With a model on your own PC, none
of that leaves it. Passwords and API keys are kept in Windows Credential Manager, and the app's memory, with the summaries and statistics, is one file next to the settings. The control panel sends nothing anywhere.

An app password gives full access to your mailbox. You can
[revoke it](https://myaccount.google.com/apppasswords) at any time.

## Develop

```
pip install -e ".[api,dev]"
pytest
```

Run `python tests/demo.py` to try the control panel with made-up mail. To package the app, `docker build -t email-sorter .` makes the container.
On Windows there is nothing to package: **Install** sets it up from this folder.

[PROJECT.md](PROJECT.md) has the current state and what comes next, [docs/PLAN.md](docs/PLAN.md) the design, and
[docs/MODULES.md](docs/MODULES.md) how to add a connection.

## Licence

[MIT](LICENSE). You can use, change and share the code, as long as you keep the copyright notice.
