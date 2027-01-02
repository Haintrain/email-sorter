# Running it on a server or cloud host

On a server, mail is sorted while your PC is off. The app needs no open port and no domain: it is one small background
program that connects out to Gmail and to your AI. Any host that runs a container all the time will do. Hosts call this a
"worker" or "background service". A host that only starts programs for web requests does not fit, except
[on a schedule](#on-a-schedule-instead). The control panel does not run there: it is only for the PC it is installed on.

Run it in **one place only**, or each place will pay for sorting the same mail. When you move it to a server, run **Uninstall** on your PC.

[Scheduled runs](../README.md#scheduled-runs) in the README lists what runs by itself, when, and how to change or pause it, on a server too.

## What to give it

| Setting | What it is |
|---|---|
| `EMAIL_SORTER_GMAIL_PASSWORD` | a Gmail [app password](https://myaccount.google.com/apppasswords), made just for this server. Secret |
| `EMAIL_SORTER_API_KEY` | the key for your AI, if it needs one. Secret |
| `CLAUDE_CODE_OAUTH_TOKEN` | only to use a Claude plan, [see below](#choosing-the-ai). Secret |
| `EMAIL_SORTER_CONFIG` | the whole text of your `config.toml`, for hosts where you cannot add a file |
| a disk at `/data` | the app's memory: what is sorted, what you corrected, tokens used. `config.toml` can also be here |

Set the secrets in your host's own secret settings. Never put them in `config.toml`, the image or the repository.

Without a disk at `/data` the app still works, because labels are in Gmail, but it forgets everything else each time it
starts:

- your corrections, what you told it with `email-sorter tell`, and your answers about unsubscribing
- a pause, so sorting starts again
- when it last ran, so it does a full run
- that Gmail or your AI refused, so it tries again
- the tokens used and the unsubscribe requests sent, so both daily limits start from zero

The image runs as user 1000, which needs to be able to write there.

## Choosing the AI

All of these go under `[ai]` in the settings:

| AI | Settings |
|---|---|
| OpenAI, Gemini, OpenRouter or any other OpenAI-compatible service | `backend = "endpoint"`, with `base_url` and `model` |
| Claude with an API key | `backend = "api"` |
| Ollama in a container next to this one | `backend = "ollama"`, `base_url = "http://ollama:11434"`, `model` |
| Claude with a Claude plan | `backend = "claude-code"`, and the image built with `--target claude-code` |

Also add its `backend` name to `allowed` under `[modules]`, or the app will not send it any mail. Add `"one-click"` too if it may
unsubscribe through a sender's link.

For a Claude plan, run `claude setup-token` on your PC and give the result to the server as `CLAUDE_CODE_OAUTH_TOKEN`. It
lasts [one year](https://code.claude.com/docs/en/team#generate-a-long-lived-token). For a ChatGPT plan there is no such
choice here: use an API key.

## With Docker Compose

On any server with Docker:

```
git clone https://github.com/Haintrain/email-sorter
cd email-sorter
cp config.example.toml config.toml      # then put in your address and choose the AI
nano .env                               # EMAIL_SORTER_GMAIL_PASSWORD=...  and the key, one per line
chmod 600 .env
docker compose up -d --build
docker compose logs -f
```

Both files are ignored by git. After changing `config.toml`, run `docker compose restart`. Other commands work inside it:

```
docker compose exec email-sorter email-sorter status
docker compose exec email-sorter email-sorter pause        # and resume
docker compose exec email-sorter email-sorter ai --test
docker compose exec email-sorter email-sorter tell "Mail from my landlord is 1 Act now"
```

## On other hosts

Point the host at this repository's `Dockerfile`, choose a worker or background service with one instance, set the
variables above, and attach a disk at `/data`.

To keep what the app learned on your PC, run **Uninstall** there and copy `state.db` and `preferences.txt` from
its [data folder](../README.md#change-the-data-folder-or-the-port) to `/data`. Without them it starts fresh, but leaves mail that already has labels alone.

If sorting was paused on the PC, it is paused on the server too, because that is saved in `state.db`. Run `email-sorter resume` there.

## On a schedule instead

If your host offers scheduled jobs, use `email-sorter run` in place of `watch`. This one command works from any schedule, in the container or
with the app installed by `pip install ".[api]"`. Give it the same settings, secrets and disk as above. Outside the container, name the data
folder in `EMAIL_SORTER_HOME`.

- **When a full run is due,** it sorts what is new and stops. Otherwise it only connects to Gmail to learn from labels you changed and
  tidy mail you have read, which uses no AI. So the host can wake it every hour.
- **To sort more often,** lower `min_hours_between_runs`. Once `daily_tokens` is used up, or after
  your AI refuses, such as at a usage limit, only one full run a day goes ahead, and one more when
  the AI's limit ends, if its service said when. This needs the disk. `run --force` does not wait.
- **While paused** with `email-sorter pause`, it stops straight away. `run --force` still sorts once.
- **Without a disk** every start is a full run, and [much is forgotten](#what-to-give-it) in between. Woken every hour, it would repeat a
  refused request every hour, which can get an account warned or blocked. So give it a disk if it runs more than once a day.
- **If Gmail refuses the sign-in,** it does not try again by itself. Correct the password, then run `email-sorter run --force` once.

## What changes for your privacy

The server holds a password to your whole mailbox, and email text passes through it. Pick a host you trust with that. If in
doubt, [revoke the app password](https://myaccount.google.com/apppasswords): the server is locked out at once.
