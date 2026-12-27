# Plan

## Goal

Keep a very full Gmail inbox usable without daily effort: every new email sorted by type and importance, and fewer
emails arriving from services that are not used. It should run by itself about once a day when the PC is on.

## How a run works

1. Windows Task Scheduler starts the app after sign-in and every 4 hours. If a full run finished in the
   last 20 hours, it only does step 2, so a failed run is retried the same day and a missed day is caught up.
2. It learns from labels you changed since the last run, and clears "Act now" from mail you have read.
3. It reads inbox mail from the last 14 days that it has not sorted, without marking it as read.
4. Claude sorts it in batches of 25. Answers outside the fixed lists are dropped and retried next time.
5. The app adds the labels.
6. It counts mail per sender over 180 days and suggests senders to unsubscribe from.

## Decisions

| Question | Choice | Why |
|---|---|---|
| Where it runs | On the PC, from Task Scheduler | Asked for, and mail stays between the PC, Gmail and Claude |
| Gmail access | IMAP with an app password | Two minutes to set up. A personal Google API app in testing mode has to be signed in again every 7 days |
| Claude access | Claude Code on the existing plan, or an API key | No extra bill by default |
| Where you see results | Gmail labels | Works on the phone, nothing new to open |
| What counts as unused | At least 5 emails in 180 days and one in the last 30, at most 10% opened, you never wrote to them, no receipt or booking in a year | Simple to explain and check. Claude is not asked to guess |
| Unsubscribing | Suggest first, automatic as a setting | Unsubscribing cannot be undone from here |

## Safety

- Email text is written by strangers. Claude gets it with no tools, and can only answer with a type and an importance.
- Unsubscribe requests go out only if Gmail verified the sender, only over HTTPS, and never to addresses inside the home
  network. Redirects are not followed.

## Stages

- [x] **1. Working app:** sorting, learning, unsubscribe, schedule, tests.
- [ ] **2. First real run on the PC:** dry run, check the sorting against a day of real mail, adjust `about_me`.
- [ ] **3. The backlog:** old mail is far too much to send to Claude one by one. Sort it by sender instead: archive
  everything old from senders you unsubscribed from, after showing the counts.
- [ ] **4. Follow-up:** notice senders that keep writing after an unsubscribe and offer to filter them.
