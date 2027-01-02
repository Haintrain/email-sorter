# Email Sorter

_Last updated: 2 January 2027_

## Goal

Keep a very full Gmail inbox usable without daily effort: every new email sorted by type and importance, and fewer emails
from services that are not used. It should work for anyone, not only for its author.

Out of scope: reading or writing mail in the app, deleting mail, and closing accounts.

## Current state

Version 0.7.0. Sorting on arrival or once a day, control panel, statistics, unsubscribing, all-time junk mail page, hosting in
a container, modules with permissions, and export and import all work.

If the port or the data folder cannot be used, the app names it and the setting that changes it: in the log for the port, and in a
message from the Start menu for the folder. Tried on Windows with a taken port and a missing drive.

Not tested with 0.7.0: a real Gmail account, real AI services, and updating a real installation from 0.6.0. The tests
use made-up mail and servers, on Windows and Linux. Also not tested: setting `EMAIL_SORTER_HOME` or `EMAIL_SORTER_PORT` for the
installed Windows task, moving the data folder by the steps in the README, `email-sorter run` from a real host's schedule, and
`email-sorter pause` and `resume` in a real container or on a server.

## Where things are

| Item | Location |
| --- | --- |
| Code | https://github.com/Haintrain/email-sorter |
| Local copy of the code, to change and test | `Repos/email-sorter`, from the base folder that holds `Projects Main` |
| The copy the author uses | `Apps/email-sorter/app`, from the same base folder. It is not a Git clone. Other people can install the app anywhere |
| Design and reasons | `docs/PLAN.md` |
| Modules, and connecting a frontend | `docs/MODULES.md` |
| Terms of Gmail and the AI services | "Terms of the services" in `docs/PLAN.md` |
| What runs by itself, and when | "Scheduled runs" in `README.md` |
| Running on a server | `docs/HOSTING.md` |
| App data | `%LOCALAPPDATA%\email-sorter` on Windows, `~/.local/share/email-sorter` elsewhere, or the folder in `EMAIL_SORTER_HOME` |
| Copies made before an upgrade or import | `backups` in the app data folder |
| Rule Check's exceptions | `.github/rule-check.toml` |

## Decisions

The reasons behind the design are in `docs/PLAN.md`. Since then:

| Date | Decision | Reason |
| --- | --- | --- |
| 2 Jan 2027 | Gmail, each AI, one-click unsubscribing and the junk list are modules behind one layer | One can change, fail or go without the others |
| 2 Jan 2027 | Nothing is allowed until the user says so, except what earlier settings already used | An update must not stop a working installation |
| 2 Jan 2027 | After a refused Gmail sign-in, wait for the user, apart from one try each time `app` or `watch` starts. After a refusal by an AI, wait for the next daily run, also when Gmail fails later in the same run and it is repeated | Repeating a refused request can get an account warned or blocked |
| 2 Jan 2027 | At most 50 unsubscribes in 24 hours, 2 to 8 seconds apart | The same |
| 2 Jan 2027 | Importing pauses sorting | The other computer may still be sorting the same mail |
| 2 Jan 2027 | Windows Task Scheduler is used only so that nothing has to be hosted. It wakes the app, and the app decides from its own settings whether a run is due | A server, a container or a cloud schedule can take over with one command |
| 2 Jan 2027 | `email-sorter pause` and `resume` do what the buttons do, and `email-sorter run` follows the pause | A server has no control panel, and its memory can arrive paused |
| 2 Jan 2027 | Past the daily token limit or after a refusal by an AI, one full run a day still goes ahead, in the app and from a schedule. More frequent ones wait | A frequent schedule cannot run up costs or repeat a refused request, and a daily one never skips a day |
| 2 Jan 2027 | MIT licence | Short and widely known. Others can reuse the code if they keep the copyright notice |
| 2 Jan 2027 | Each pull request runs Rule Check from `projects-main`, at a fixed version. Dependabot offers new ones monthly | It finds full paths, AI credit, missing files and broken links. A mistake in a newer version cannot break this project |
| 2 Jan 2027 | The control panel and the commands use only the app's own functions, never the database or a module directly. The methods of `State` count as such functions. `tests/test_layer.py` checks every file except the storage | A new frontend can connect, or the storage change, without changing the rest |

## Design summary

Python with one required library (`keyring`). One background program sorts mail and serves the control panel on this computer
only. Settings are a text file, memory is one SQLite file with numbered migrations, and passwords are in the system's
credential store. Gmail is reached over IMAP with an app password.

## Risks and unconfirmed points

- Google could end app passwords. The mail module would then need Google's own sign-in.
- Whether an AI program reports a refusal is read from its message, so a new wording could be taken for a passing fault.
- Old mail cannot be restored from an export: it only holds what the app knows about mail.

## Next steps

1. Update an installation from 0.6.0, and watch a day of real sorting.
2. The backlog: old mail is far too much to send to an AI one by one. Sort it by sender instead: archive everything old from
   senders you unsubscribed from, after showing the counts.
3. Notice senders that keep writing after an unsubscribe, and offer to filter them.

Possible later:

- Make the list of old junk mail from the app, and join or separate senders by hand.
- Another mail provider, as a second `mail` module with a way to choose between them.
- The control panel on a phone. It would need a real sign-in and HTTPS.
- Automations through the panel's `/api`, with a key of their own.
- A window of its own with a tray icon.

## Open questions

- Should mail older than three weeks be archived regularly, or only when asked?
