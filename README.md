# Email Sorter

Sorts your Gmail once a day while your PC is on. Claude gives every new inbox email a type and an importance, and the
app finds senders you never open so you can unsubscribe from them.

You use it from Gmail itself, on any device, through labels:

| Label | Meaning |
|---|---|
| `Priority/1 Act now` to `Priority/4 Noise` | how much the email matters |
| `Type/Jobs`, `Type/Money`, `Type/Orders`, `Type/Creators`, ... | what it is |
| `Unsubscribe/1 Suggested` | you never open this sender and there is no sign you use the service |
| `Unsubscribe/2 Do it` | put this on any email and the next run unsubscribes from its sender |
| `Unsubscribe/3 Never` | put this on an email to stop suggestions about its sender |

Once you have read an `Act now` email, it moves to `Worth reading`. To keep a read email urgent, put `Act now` back on it
and take `Worth reading` off.

If a label is wrong, change it in Gmail. The next run learns from the change.

## Set it up (Windows, about 5 minutes)

You need Python 3.11 or newer, and one way to reach Claude:

- the **Claude Code command line**, signed in with a paid Claude plan. The Claude desktop app alone is not enough. No API
  key and no separate bill; runs count towards your plan's usage limits. [Install it](https://code.claude.com/docs/en/setup)
  and sign in:

  ```powershell
  irm https://claude.ai/install.ps1 | iex
  & "$env:USERPROFILE\.local\bin\claude.exe" auth login
  ```

- or a **Claude API key** in `ANTHROPIC_API_KEY`, billed per use. Also run `.\.venv\Scripts\pip install -e ".[api]"`.

Then:

1. Turn on [2-Step Verification](https://myaccount.google.com/security) if it is off, and create an
   [app password](https://myaccount.google.com/apppasswords).
2. In PowerShell:

   ```powershell
   git clone https://github.com/Haintrain/email-sorter
   cd email-sorter
   powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
   ```

3. See what it would do, without changing anything:

   ```powershell
   .\.venv\Scripts\email-sorter run --dry-run
   ```

The install script also adds a Windows scheduled task. It starts 3 minutes after you sign in and every 4 hours after
that. New mail is sorted if the last full run was over 20 hours ago; the other starts only pick up your label changes and
clear `Act now` from mail you have read. If the PC was off for days, the next run catches up on
the last 14 days, up to 200 emails at a time.

## Commands

```
email-sorter run --force     sort now
email-sorter run --dry-run   show the sorting, change nothing
email-sorter tell "..."      say how to sort something, in your own words
email-sorter review          go through the unsubscribe suggestions one by one
email-sorter archive --days 21   move older mail out of the inbox (--dry-run counts, --undo puts it back)
email-sorter status          last run, last problem, totals
```

Settings are in `%LOCALAPPDATA%\email-sorter\config.toml`. [config.example.toml](config.example.toml) lists them all.
What you `tell` it is in
`preferences.txt` next to them, one line each. To remove the schedule: `.\scripts\install.ps1 -Uninstall`.

## What it can and cannot do

- **It never deletes mail.** By default it only adds labels. `archive` moves old mail to All Mail and labels it
  `Archived by Email Sorter`. `archive_noise = true` also moves `4 Noise` out of the inbox.
- **Unsubscribing waits for your yes.** `mode = "auto"` under `[unsubscribe]` removes that step.
- It unsubscribes by the sender's one-click link, or by sending their unsubscribe address an email from you. If a sender
  offers only a web page, `email-sorter review` lists the link for you to open.
- "Never open" means Gmail still shows the emails as unread. Emails you only read in the notification count as unopened.
- It does not close accounts.

## Privacy

For each new email, the sender, subject and first 500 characters go to Claude. Nothing else leaves your PC. The app
password is kept in Windows Credential Manager, and the app's memory is one file next to the settings.

An app password gives full access to your mailbox. You can
[revoke it](https://myaccount.google.com/apppasswords) at any time.

## Develop

```
pip install -e ".[api,dev]"
pytest
```

The design and what comes next are in [docs/PLAN.md](docs/PLAN.md).
