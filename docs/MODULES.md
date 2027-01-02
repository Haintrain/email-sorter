# Modules

Everything outside the app is a module: one file in `src/email_sorter/modules/`.

```
pages, commands and runs  <->  layer.py  <->  modules/*.py
```

- **Modules** each do one thing: Gmail, one AI, one-click unsubscribing, the list of old junk mail.
- **The layer** (`layer.py`) is the only way between them and the app. It finds the modules by itself, checks what you
  allowed, hands each one only its own key, and checks what comes back.
- **The formats** they share are in `contract.py`.

If a module is broken or removed, it is left out, *Settings* says so, and the rest keeps working.

| Kind | What it must have | Modules now |
|---|---|---|
| `mail` | `connect(address, password)`, which gives a `MailBox` | `gmail` |
| `ai` | `connect(settings)`, which gives a function from a prompt and a JSON schema to text. Optional: `find`, `sign_in`, `models` | `claude-code`, `codex`, `api`, `endpoint`, `ollama` |
| `unsubscribe` | `request(url)`, which gives the HTTP status | `one-click` |
| `list` | `found(folder)` and `read(folder)`, which gives `OldMail` rows | `junk-list` |

The app uses the first `mail` and the first `unsubscribe` module it finds. Choosing between several is not built yet.

## Example

The app asks the layer, and never names a module:

```python
ask = layer.ask_ai(config)      # stops with an explanation if the AI is off, missing or not allowed
reply = ask(prompt, schema)
```

A whole AI module, `modules/my_ai.py`:

```python
from ..contract import AI_GETS, AISettings, Ask, Module, Preset
from ._http import request_json

MODULE = Module(
    name="my-ai",                       # used in the settings, so never change it
    kind="ai",
    title="My AI",
    gets=AI_GETS,                       # shown to the user, who decides
    goes_to="my-ai.example",
    presets=(Preset(7, "My AI", "What to know before choosing it."),),
    uses=frozenset({"key", "model"}),   # the fields to fill in
    key_server="https://my-ai.example",
)


def connect(settings: AISettings) -> Ask:
    def ask(prompt: str, schema: dict) -> str:
        body = {"model": settings.model, "prompt": prompt, "schema": schema}
        return request_json("https://my-ai.example/ask", body, settings.key)["text"]

    return ask
```

## Adding one

1. Read the service's current terms, limits and price. If automating it is not allowed, give the user a link instead.
2. Add one file to `modules/`. No list needs editing: the choices in the control panel and the commands come from `MODULE`.
3. Add tests with made-up answers, never with the real service.
4. Run the tests. `tests/test_layer.py` fails if anything reaches past the layer.

## Removing one

Delete its file and its tests. What it already brought in stays. If the settings still name it, sorting stops with an
explanation until another AI is chosen, and everything else goes on.

## Connecting a frontend

A frontend is anything a person uses the app through. Now these are the control panel (`panel.py`) and the commands (`cli.py`).
A new one is one more file in `src/email_sorter/` that calls the app's own functions:

| For | Use |
|---|---|
| What the app remembers, such as sorted emails, suggestions and the pause | `open_state()` in `state.py`, and the methods of the `State` it gives |
| Settings | `config.py` |
| Sorting, unsubscribing and archiving | `run.py` |
| Statistics, export and import | `stats.py`, `backup.py` |
| Gmail, the AI or any other module | `layer.py` |

```python
from contextlib import closing

from .state import open_state

with closing(open_state()) as state:
    print(state.count_sorted(), [row["subject"] for row in state.recent(5)])
```

1. Write the file. If a function is missing, add it to the app's file, such as a method of `State`, and not to the frontend.
2. Give it a way to start, such as a command in `cli.py`.
3. Run the tests. `tests/test_layer.py` fails if it opens the database, runs SQL or imports a module.

A program outside the app cannot connect yet: the panel's `/api` only answers a browser that the app opened.

## Rules

- Import `contract.py`, shared helpers that start with `_`, and libraries. Nothing else from the app, and no other module.
- Say truthfully in `gets` and `goes_to` what it receives and where that goes. It gets nothing until the user allows it.
- Never look for keys or passwords other than the ones you are given.
- Raise `AIRefused` or `MailRefused` when a service says no: a wrong password, a security check, a limit. The app then stops
  asking. If the service says when its limit ends, pass that time as `AIRefused(text, until)`, and the app tries once after it.
  Never guess a time. Raise `AIError` or `MailLost` for trouble that may pass.
- Never work around a refusal.

## Permissions

They are in `config.toml`, and under *Settings* in the control panel:

```toml
[modules]
allowed = ["gmail", "claude-code", "one-click"]
```

Settings from before version 0.7 have no such list. Everything they used stays allowed until you first change a permission or
choose an AI. From then on, only what is listed is allowed.

## No repeats

The app's own memory (`state.py`) has one record of sorted emails, by Gmail's permanent message id. It is checked before an
email is downloaded or sent to an AI. Modules do not keep records of their own.
