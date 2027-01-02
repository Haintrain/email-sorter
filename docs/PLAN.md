# Design

## Goal

Keep a very full Gmail inbox usable without daily effort: every new email sorted by type and importance, and fewer
emails arriving from services that are not used. It should run by itself, on the PC or on a server.
[Scheduled runs](../README.md#scheduled-runs) has the times and settings.

## How a run works

1. Something starts it, such as a schedule. While sorting is paused, it stops here. If a full run is not due yet, it only does step 2. A failed run
   stays due, so it is retried the same day and a missed day is caught up. The retry leaves out an AI that refused.
2. It learns from labels you changed since the last run, and clears "Act now" from mail you have read.
3. It reads inbox mail from the last 14 days that it has not sorted, without marking it as read.
4. The chosen AI sorts it in batches of 25. Answers outside the lists in the settings are dropped and retried next time.
5. The app adds the labels.
6. It counts mail per sender over 180 days and suggests senders to unsubscribe from.

That is the schedule for the `run` command. With `app`, which Install.cmd sets up, or `watch` on a server, the app stays connected instead. It keeps asking Gmail for news, which uses no AI. New mail is sorted at
once, steps 2 and 6 still happen, and the full run is done when it is due.

## Decisions

| Question | Choice | Why |
|---|---|---|
| Where it runs | On the PC, from Task Scheduler. Or in a container | The PC keeps mail between it, Gmail and the chosen AI, and nothing has to be hosted. A server also works while the PC is off |
| Summaries | One line per email, in the same question as the sorting | Costs only the words of the summary. The mail is not sent twice |
| Noticing new mail | Ask Gmail over the open connection once a minute | No Google Cloud project or public address needed, a dead connection shows within a minute, and mail that arrives together shares one question |
| Cost of sorting on arrival | A daily token limit, fewer corrections shown with small batches, and one try per email | One email alone costs about four times its share of a full batch |
| Hidden mail | Out of the inbox, still under its label | Nothing is lost, and it works in every mail app |
| Gmail access | IMAP with an app password | Two minutes to set up. A personal Google API app in testing mode has to be signed in again every 7 days |
| AI access | Claude Code by default. Also Codex, the Claude API, any OpenAI-compatible server, or Ollama | No extra bill by default, and nobody is tied to one company. A model on the PC keeps email text at home |
| Default Claude model | Sonnet, with one line of instructions instead of Claude Code's own | Sorting is a light job, and this uses less of the plan |
| Types and importance | Two lists in the settings, where the order of importance has a meaning | Every inbox is different. First is urgent, second is where read mail goes, last is noise |
| Where you see results | Gmail labels, and a control panel | Labels work on the phone. The panel shows what is new, and has all the settings |
| Form of the control panel | Pages in the browser, served by the app itself, no framework | One thing to install, and the same pages can later sit in a window of their own, on a server or on a phone |
| Background program | One, always on, for both paces | The panel is there when it is opened, and pausing or changing the pace does not touch Windows |
| Mail in the control panel | A list of what is not opened yet. Each email opens at the provider | It sorts mail and is not a mail program. A link works the same for any provider |
| What counts as unused | At least 5 emails in 180 days and one in the last 30, at most 10% opened, you never wrote to them, no receipt or booking in a year | Simple to explain and check. The AI is not asked to guess |
| Old junk mail | Read from a CSV file in the data folder each time, not from the database | It takes a fraction of a second. The app's memory stays as it is, and removing the file removes the page |
| One sender in old junk mail | A website, and websites that share a sender name used at least 5 times on each | Works for anyone's mail without a list of companies, and follows a company that changed its name and address. Joining by hand can come later, in the data folder |
| Unsubscribing | Suggest first, automatic as a setting | Unsubscribing cannot be undone from here |

## Parts

Pages and runs reach Gmail, the AIs and other outside services only through one layer. [MODULES.md](MODULES.md) explains it.

## Terms of the services

Each page was opened and read on 2 January 2027. Terms change, so read them again before changing how the app uses a service.

| Service | Terms |
|---|---|
| Gmail | [Google Terms of Service](https://policies.google.com/terms) and [Gmail Program Policies](https://support.google.com/mail/answer/16734397) |
| Claude Code, on a Claude plan | [Consumer Terms](https://www.anthropic.com/legal/consumer-terms) for a personal plan, [Commercial Terms](https://www.anthropic.com/legal/commercial-terms) for Team and Enterprise. Also the [Usage Policy](https://www.anthropic.com/legal/aup) and [Claude Code's own rules](https://code.claude.com/docs/en/legal-and-compliance) |
| Claude, with an API key | [Commercial Terms](https://www.anthropic.com/legal/commercial-terms) and [Usage Policy](https://www.anthropic.com/legal/aup) |
| Codex, on a ChatGPT plan | [Terms of Use](https://openai.com/policies/row-terms-of-use/), or the [Europe Terms of Use](https://openai.com/policies/eu-terms-of-use/) in the EEA, Switzerland and the UK. [Services Agreement](https://openai.com/policies/services-agreement/) for a business plan |
| Ollama | [Terms of Service](https://ollama.com/terms), and the [licence of the program](https://github.com/ollama/ollama/blob/main/LICENSE) |
| Any OpenAI-compatible server | The terms of the service you pick apply. Read them before you connect it |

The app or its documents name these as examples of the last row:

| Example | Terms |
|---|---|
| OpenAI, with an API key | [Services Agreement](https://openai.com/policies/services-agreement/) |
| Gemini | [Gemini API Additional Terms](https://ai.google.dev/gemini-api/terms) |
| OpenRouter | [Terms of Service](https://openrouter.ai/terms), and those of the model you choose there |
| LM Studio | [App Terms](https://lmstudio.ai/app-terms) |
| Jan | [Licence](https://github.com/janhq/jan/blob/main/LICENSE) |

A model that runs on your own computer also has a licence of its own.

## Safety

- Email text is written by strangers. The AI gets it with no way to run commands, read files or go online, and can only answer with a type, an importance
  and a line of text, which is shown but never acted on.
- The control panel shows subjects and sender names as text, never as HTML, and its content policy allows no scripts but its own.
- The panel listens on 127.0.0.1. A browser gets in with a signed ticket that lasts a minute. Requests from other websites, and names pointed at
  this PC, are refused.
- An API key is saved for one server in Windows Credential Manager. Changing the address does not send the old key along.
- A module gets nothing until the user allows it, and never another module's key.
- A refused sign-in is not repeated until the user acts or `app` or `watch` is started again. After a refusal by an AI, the next try is the next daily run.
  If the service said when its limit ends, there is one try after that time too, at least 15 minutes after the refusal.
- Unsubscribe requests go out only if Gmail verified the sender, only over HTTPS, and never to addresses inside the home
  network. Redirects are not followed.

What works now and what comes next are in [PROJECT.md](../PROJECT.md).
