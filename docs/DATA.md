# Data storage

The assistant uses **SQLite**, in a single file: `data/history.db`. SQLite ships with Python, so there is no database server to install. The code is in `app/store.py`.

Not everything is in SQLite. Region notes and settings are stored as JSON.

| Location | Content |
|---|---|
| `data/history.db` | Advice history, questions and answers, and AI calls per day |
| `data/games.json` | The list of games and the notes for each region |
| `data/settings.json` | Settings |
| `data/shots/` | The screenshot for each piece of advice, full size and small |
| `data/icons/` | Map icons that are still unknown or were named by the player |
| `data/vision_tests.json` | AI model test results |
| `providers.json` (main folder) | Providers, API keys, and the model in use |

`data/` and `providers.json` are excluded from git.

## Tables in history.db

### history

One row for each piece of advice or question.

| Column | Content |
|---|---|
| `id` | Sequence number, also the name of its image file |
| `created_at` | Creation time, by the PC clock |
| `kind` | `tip` for advice, `question` for a question and answer |
| `question` | The player's question. Empty for advice |
| `title`, `body` | Title and text of the advice, or the AI answer in `body` |
| `source` | Where it came from: numbers on screen, the AI model name, or the source of a tip |
| `tip_id` | Code of the rule or tip, used to avoid repeats. Empty for AI advice |
| `state` | Numbers read from the screen, as JSON |
| `region` | Region name at that time. Empty for questions |
| `game` | Game number, the same as `id` in `games.json` |
| `shot` | `1` while the image is still stored |
| `rating`, `comment` | The player's rating (`good` or `bad`) and comment |

### ai_calls

| Column | Content |
|---|---|
| `day` | Date |
| `count` | Number of AI calls on that date, used for the daily limit |

## Inside games.json

```json
{
  "active": 1,
  "games": [
    {"id": 1, "name": "Game 1", "regions": {"RegionName": {}}}
  ]
}
```

`active` is the game being recorded. Each region stores its resources, fertility, buildings, exports and imports, the player's note, and the last numbers from the screen. The full list is in the `Region` class in `app/store.py`.

The `game` and `region` columns in SQLite refer to this file. The code keeps them in step, not the database, so don't rename a region directly in the JSON. Use the My region page.

## If games.json is damaged

The assistant saves a copy of the damaged file as `data/games.broken-<time>.json`, continues with the part it can still read, and shows a message on the web page. If the JSON can't be parsed at all, region notes start empty.

To restore it, close the assistant, repair the copy, and save it as `data/games.json`. These copies are never deleted automatically, not even when you delete a game in the app. Delete them yourself when you no longer need them.

## How long data is kept

- Images: the last 200 pieces of advice. Older advice stays, without its image.
- History, questions, and region notes: until the player deletes them.

## What gets deleted together

Deleting in the app is permanent. There is no recycle bin.

| You delete | Also deleted |
|---|---|
| A game | All of its regions, advice, questions, and images |
| A region | Its advice and images. Questions stay, because they are recorded per game, not per region |
| One piece of advice | Its image |
| Delete all in Advice history | All advice and images from **every** game |
| Delete all in Ask | All questions and answers from **every** game |

Settings, providers, model test results, AI call counts, and learned icons are not deleted.

## Making a backup

1. Close the assistant's black window.
2. Copy the `data/` folder.
3. Copy `providers.json` too if you want to back up providers. Keep it somewhere safe, because it contains API keys.

To restore, close the assistant and put the copies back.

## Looking inside the database

Open a copy of `data/history.db` with DB Browser for SQLite, or run this from the main folder. It opens the database read-only.

```bat
.venv\Scripts\python -c "import sqlite3; [print(r) for r in sqlite3.connect('file:data/history.db?mode=ro', uri=True).execute('SELECT id, created_at, kind, title FROM history ORDER BY id DESC LIMIT 10')]"
```
