# Plan

## Goal

Keep a very full Gmail inbox usable without daily effort: every new email sorted by type and importance, and fewer
emails arriving from services that are not used. It should run by itself, about once a day or as
mail arrives, on the PC or on a server.

## How a run works

1. Something starts it, such as a schedule. If a full run finished in the
   last 20 hours, it only does step 2, so a failed run is retried the same day and a missed day is caught up.
2. It learns from labels you changed since the last run, and clears "Act now" from mail you have read.
3. It reads inbox mail from the last 14 days that it has not sorted, without marking it as read.
4. The chosen AI sorts it in batches of 25. Answers outside the lists in the settings are dropped and retried next time.
5. The app adds the labels.
6. It counts mail per sender over 180 days and suggests senders to unsubscribe from.

That is the schedule for the `run` command. With `app`, which Install.cmd sets up, or `watch` on a server, the app stays connected instead. Every minute it asks Gmail for news, which uses no AI. New mail is sorted at
once, steps 2 and 6 still happen, and the full run is done when it is due.

## Decisions

| Question | Choice | Why |
|---|---|---|
| Where it runs | On the PC, from Task Scheduler. Or in a container | The PC keeps mail between it, Gmail and the chosen AI. A server also works while the PC is off |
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

## Safety

- Email text is written by strangers. The AI gets it with no way to run commands, read files or go online, and can only answer with a type, an importance
  and a line of text, which is shown but never acted on.
- The control panel shows subjects and sender names as text, never as HTML, and its content policy allows no scripts but its own.
- The panel listens on 127.0.0.1. A browser gets in with a signed ticket that lasts a minute. Requests from other websites, and names pointed at
  this PC, are refused.
- An API key is saved for one server in Windows Credential Manager. Changing the address does not send the old key along.
- Unsubscribe requests go out only if Gmail verified the sender, only over HTTPS, and never to addresses inside the home
  network. Redirects are not followed.

## Stages

- [x] **1. Working app:** sorting, learning, unsubscribe, schedule, tests.
- [x] **2. First real run on the PC:** sorting, unsubscribing and the daily schedule in use on a real inbox.
- [x] **Editable types and importance, and a choice of AI.**
- [x] **Clearing the inbox:** `archive` moves mail older than a chosen age out of the inbox, and can undo it.
- [x] **Sorting on arrival, hiding chosen labels, and hosting in a container.**
- [x] **Control panel and statistics.**
- [x] **All-time junk mail:** a page that looks back at a list of old promotions.
- [ ] **3. The backlog:** old mail is far too much to send to an AI one by one. Sort it by sender instead: archive
  everything old from senders you unsubscribed from, after showing the counts.
- [ ] **4. Follow-up:** notice senders that keep writing after an unsubscribe and offer to filter them.

## Possible later

- **Old junk mail.** Make the list from the app, and join or separate senders by hand.
- **Other mail providers.** Only `mailbox.py` and the unsubscribe email know Gmail. Another provider needs the same
  methods as `Mailbox`: search, labels (or folders), stable message ids, read and unread, and `web_link` to open an email. The searches are written in Gmail's language, so that is where
  most of the work is.
- **A phone.** The pages fit a small screen already. They would need to be served from a place the phone can reach, with a real sign-in
  and HTTPS instead of the ticket.
- **Automations.** The pages talk to the app through `/api`, which could also serve other programs, with a key of their own.
- **A window of its own** with a tray icon, around the same pages.
