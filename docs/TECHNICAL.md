# Technical notes

For anyone who wants to change the code.

## Technology

Python 3.13, FastAPI and uvicorn (local server), httpx (AI providers), Pillow and numpy (images), the OCR built into Windows, tkinter (advice box), SQLite and JSON (data), and HTML, CSS, and JavaScript without a framework.

## How advice is made

1. The trigger is a hotkey or an interval, and it only works while Manor Lords is the active window.
2. `capture.py` captures the game window.
3. `screen.py` reads the numbers in the top bar, the date, and the region name. Doubtful numbers are dropped.
4. `engine.py` picks advice in this order:
   1. Urgent matters from the numbers on screen (`coach.py`, priority 80 and up). Shown instantly, without AI.
   2. AI (`advisor.py`), if a model has passed the test and the daily limit is not used up.
   3. Other advice from the numbers on screen.
   4. Built-in tips (`knowledge/tips.json`), when nothing fits the region yet.
5. The advice is saved to the history, then shown by `overlay.py`.

In interval mode the assistant stays quiet when the AI finds nothing important. With the hotkey the player always gets something. Advice with the same code is held back for 15 minutes, unless the player presses the hotkey and there is nothing else to say.

Advice that finishes while the player is in another window is held for up to 5 minutes, then shown when they return to the game.

## Recognising regions

Every 15 seconds while the game is active, `scout.py` records resource icons on the map, building panel titles, and "construction finished" messages. Anything doubtful is put to the player on the My region page.

A new region name must be read twice in a row before it is recorded. A new game is assumed when a developed region suddenly returns to the starting state: 5 families, none of them working.

## Code structure

| File | Job |
|---|---|
| `app/main.py` | Entry point |
| `app/engine.py` | Triggers, choosing advice, and memory of the active region |
| `app/capture.py` | Captures the game window |
| `app/screen.py` | Reads numbers and text |
| `app/scout.py` | Recognises icons and buildings |
| `app/coach.py` | Advice rules based on the numbers on screen |
| `app/strategy.py` | Region review, plan, and trade |
| `app/advisor.py`, `app/prompts.py` | Requests to the AI and checks on its answers |
| `app/providers.py` | Provider list, talking to the AI, and the image test |
| `app/overlay.py`, `app/card.py` | Show and draw the advice box |
| `app/store.py` | Storage, see [DATA.md](DATA.md) |
| `app/web.py` | API for the web page |
| `app/lang.py` | The language in use |
| `app/static/` | Web page |
| `app/knowledge/` | Tips, digit shapes, and icons |

## Rules for changes

- **Don't guess.** Unknowns are reported as "can't be judged yet". Strategy claims must name a source, and prices are never stated.
- **Two languages.** Player-facing text is in Indonesian and English. Python uses `tr("Indonesian", "English")`. The web page uses the Indonesian sentence as the key in `app/static/en.js`. Code comments and documentation are in English.
- **Indonesian identifiers.** Some internal codes are Indonesian, such as page names (`saran`, `wilayah`) and tip ids. They are stored in player data or used in links, so renaming them needs a migration.
- **Web API requests.** Every request other than GET must carry the header `X-Assistant: 1`. The server only accepts local addresses.
- **API keys** live only in `providers.json` and must never appear in code, logs, or documents.

Python changes take effect after restarting `start.bat`.

## Updating libraries

All versions are pinned in `requirements.txt`, including supporting libraries. To update, change the version, reinstall, then run the tests:

```bat
.venv\Scripts\python -m pip install -r requirements.txt
```

## Running the tests

```bat
.venv\Scripts\python -m unittest
```

## Managing providers from the terminal

```bat
.venv\Scripts\python -m app.providers list
.venv\Scripts\python -m app.providers test <provider> <model>
.venv\Scripts\python -m app.providers use <provider> <model>
```

## Known limits

- The assistant cannot tell which save is loaded.
- Screen reading is tuned for a 1080 pixel high game and scaled from there. Other resolutions have not been tested in the game.
- Switching to a second region, detecting a new game, and recognising fish, bandits, and mine types have not been proven in real play.
- Helpful or Wrong ratings do not change the advice automatically yet.
