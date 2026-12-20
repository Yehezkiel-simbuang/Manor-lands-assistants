# Manor Lords Assistant: plan

The original plan and the reasons behind decisions, written on 20 December 2026. For the current state, see [README.md](README.md), [docs/DATA.md](docs/DATA.md), and [docs/TECHNICAL.md](docs/TECHNICAL.md).

## Goal

Keep new Manor Lords players company. Short advice appears in a small box at the top right of the screen, without a phone and without getting in the way of the game.

**Principle:** the player is in charge. At most one piece of advice at a time, offered as a choice with a reason. It never judges the shape of the village or the play style.

**The first version succeeds if:**
- Advice appears within 15 seconds of pressing the key.
- The top bar is read correctly in at least 9 of 10 test screenshots.
- The player really uses at least half of the advice.

**Out of scope:** controlling the game, reading its memory, and Android or iOS apps.

## Focus of the advice

Basics first. Strategy and trade follow once homes, food, and firewood are safe. Every claim names its source, prices are never stated, and unknowns are reported as "can't be judged yet".

## Decisions

| Topic | Choice | Reason |
|---|---|---|
| Showing advice | A box at the top right of the game | Clicks pass through to the game and it disappears by itself |
| Web page | Local only | It can only be opened from this PC |
| Trigger | Hotkey or interval, chosen in Settings | The player decides how often |
| AI | Multiple providers with an OpenAI-style API | Switching only takes a URL, an API key, and a model |
| Model | Chosen from `/v1/models`, must pass an image test to read the screen | A model name does not prove that it can read images |
| Storage of keys | `providers.json`, not `.env` | Providers and models can be changed at any time from the web page |
| Language | Python 3.13 | Good libraries for screenshots and web servers |

A combo model in 9router can switch models by itself, so every model in the combo must be able to read images.

## Stages

1. **First version (done).** Advice box, hotkey and interval, built-in tips, history, questions, and the models page.
2. **Smarter advice (partly done).** Region notes, trade advice, and ratings are in place. Still open: letting the AI see trends over time, and using ratings to improve advice.
3. **Optional.** Spoken advice, and a phone view.

## Cost estimate

Direct Claude API prices, for comparison only. Costs through 9router or DeepSeek follow each provider's own prices.

A rough estimate for one piece of advice is 5,000 input tokens (a 1080p image of about 2,700 tokens, plus crops and text) and 1,000 output tokens.

| Model | Per advice | 30 pieces |
|---|---|---|
| Opus 5.5 | ~$0.04 | ~$1.20 |
| Sonnet 5.5 | ~$0.02 | ~$0.60 |
| Haiku 5.5 | ~$0.001 | ~$0.03 |

Real costs have not been measured. They rise when a model thinks longer.

## Risks

| Risk | Response |
|---|---|
| Small digits misread | Crop and enlarge, and drop doubtful numbers |
| Advice doesn't match the game version | Tips and claims name their source and version |
| Black screenshot in fullscreen | Use Borderless or Windowed mode |
| Other windows get sent by accident | Only the Manor Lords window is captured, and only while it is active |
