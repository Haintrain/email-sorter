# Email Sorter

Sorts a Gmail inbox by type and importance with an AI the user chooses, and helps unsubscribe from unused senders. For anyone
with a Windows PC or a small server.

Read `PROJECT.md` for the current state, decisions and next steps, and update it in the same pull request when any of them change.

## Commands

- Set up: `pip install -e ".[api,dev]"`
- Run with made-up mail: `python tests/demo.py`, then open the address it prints (`--new` shows the first-time setup)
- Run for real: `email-sorter app`, then `email-sorter open`
- Test: `pytest`
- Install on Windows: double-click `Install.cmd`. Container: `docker build -t email-sorter .`

## Layout

- `src/email_sorter/modules/`: one file per outside service or optional feature
- `src/email_sorter/layer.py`: the only way between the app and those modules
- `src/email_sorter/contract.py`: the formats both sides share
- `src/email_sorter/web/`: the control panel's pages, plain JavaScript without a build step
- `docs/`: `MODULES.md` how modules work, `PLAN.md` design and reasons, `HOSTING.md` servers

## Rules for this project

- This repository is public. Never put a real address, sender, subject or file path of a person in code, tests, commits or pull requests.
- Only `layer.py` imports from `modules/`, and modules import only `contract.py`. `tests/test_layer.py` checks this.
- Email text is hostile. The AI that reads it gets no tools, and its answers are only shown as text or matched against the lists.
- Never delete mail. Unsubscribe only after a yes, unless the user turned on `auto`.
- After a refusal by Gmail or an AI, stop and wait. Do not add retries around it. The one exception is a single try after the time an AI's
  service gave for the end of its limit.
- To change the database, add an entry to `MIGRATIONS` in `state.py`. Never edit a released one.
- Settings that worked in an earlier version must keep working.
- The app's texts use short, plain words, and name Gmail's own buttons and labels exactly.
- Tests use `.example` addresses and no real service.

## Never commit

- `config.toml`, `preferences.txt`, `state.db`, `panel.key`, exports (`email-sorter-*.zip`), logs, CSV lists of mail, `.env`
