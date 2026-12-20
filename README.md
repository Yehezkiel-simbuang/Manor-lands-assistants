# Manor Lords Assistant

A companion for players who are new to Manor Lords. It reads the game screen, keeps notes about your region, and shows short advice at the top right of the screen. Advice is also kept on a local web page.

It does not control the game or read its memory. Every decision stays yours.

> This is an unofficial fan project. It is not affiliated with or endorsed by the makers of Manor Lords.

## Requirements

- Windows 10 or 11
- Python 3.13 (the version used during development)
- Manor Lords with the game language set to English, in **Borderless** or **Windowed** mode
- The English (en-US) OCR language pack for Windows, used to read region names, dates, and building names
- Optional: an AI provider with an OpenAI-style API, such as 9router or DeepSeek

## Getting started

1. Double-click `start.bat`. The first run installs what it needs, so you must be online.
2. The web page opens at <http://127.0.0.1:8777>.
3. The page starts in Indonesian. Click **English** in the sidebar to switch the page and the advice.
4. Open Manor Lords and press **F8** to ask for advice.

Keep the black window open. Closing it stops the assistant.

## Web pages

| Page | What it is for |
|---|---|
| Advice history | Look back at advice with its screenshot, and mark it Helpful or Wrong |
| My region | Check and edit region notes, and manage your games |
| Strategy | A review of your region, the next steps, and export or import ideas |
| Ask | Ask the AI about your game |
| AI models | Add providers, test models, and choose one |
| Settings | Advice key, time between advice, how long the box stays, and the daily AI call limit |

## Setting up AI

Without AI you still get advice from the numbers on screen and the built-in tips. The Ask page needs AI.

1. Open **AI models** and add a provider: name, URL, and API key.
2. Test the model you want. The assistant sends an image with random numbers to check that the model can read images.
3. Choose that model.

Text-only models also work, but they cannot see your screen.

## Starting a new game

The assistant cannot tell which save is loaded. On the **My region** page, press **Start new** or pick the matching game so notes don't get mixed up.

## Troubleshooting

| Problem | What to check |
|---|---|
| F8 does nothing | The game must be the active window and advice must not be paused. Also check the message on the web page, since another program may be using the key |
| Advice takes long | The AI can need up to a minute. A "Preparing your advice" box shows while you wait |
| "The captured screen is black" | Switch the game to Borderless or Windowed mode |
| The AI failed | It rests for 10 minutes while advice from the screen keeps working. Try testing another model |
| "The running assistant is an old version" | Close the black window, open `start.bat` again, then press Ctrl+F5 in the browser |

## Privacy

- The web page can only be opened from your own PC.
- Your game data stays in the `data/` folder.
- When AI is used, this is sent to the provider you chose: the numbers and text read from the screen, your region notes, and a screenshot of the game if the model can read images. The Ask page also sends your question and a few earlier questions and answers. It includes a screenshot only if you tick the box.
- API keys are stored as plain text in `providers.json`. Never share that file.

## More documentation

- [docs/DATA.md](docs/DATA.md): database, data files, backups, and deletion
- [docs/TECHNICAL.md](docs/TECHNICAL.md): how it works and how the code is organised
- [PLAN.md](PLAN.md): the original plan and the reasons behind decisions

## License

The code is released under the [MIT License](LICENSE).

This does not cover:

- The fonts in `app/static/fonts/`, which are under the SIL Open Font License. See the license files in that folder.
- Images from Manor Lords in `app/knowledge/icons.png` and `tests/shots/`, which belong to the makers of the game.
