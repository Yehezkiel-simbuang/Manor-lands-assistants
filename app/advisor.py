"""Advice for beginners: from the AI (reads the screen) or from the built-in tips."""

import json
from pathlib import Path

from . import coach, prompts, strategy
from .lang import tr
from .providers import Provider, ProviderError
from .store import Region

TIPS: list[dict] = json.loads(
    (Path(__file__).parent / "knowledge" / "tips.json").read_text(encoding="utf-8")
)


def tips() -> list[dict]:
    return [{"id": t["id"], **{k: tr(*t[k]) for k in ("title", "body", "source")}} for t in TIPS]


def style() -> str:
    return tr(*prompts.STYLE) + "\n".join(f"- {t['title']}: {t['body']}" for t in tips())


def parse_tip(text: str) -> dict | None:
    decoder = json.JSONDecoder()
    for i, char in enumerate(text):
        if char != "{":
            continue
        try:
            data, _ = decoder.raw_decode(text[i:])
        except ValueError:
            continue
        if "tip" not in data:
            continue
        tip = data["tip"]
        if tip is None:
            return None
        if isinstance(tip, dict) and all(isinstance(tip.get(k), str) and tip[k].strip() for k in ("title", "body")):
            return {"title": _shorten(tip["title"], 60), "body": _shorten(tip["body"], 400)}
        break
    raise ProviderError(tr("AI menjawab dengan format yang tidak dikenal.", "The AI replied in an unknown format."))


def _shorten(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def ai_tip(
    provider: Provider, model: str, images: list[bytes], state: dict, texts: list[str], recent: list[str],
    region_name: str = "", region: Region | None = None,
) -> dict | None:
    def bullets(items):
        return "\n".join(f"- {i}" for i in items) or tr("(tidak ada)", "(none)")

    prompt = tr(*prompts.TIP_PROMPT).format(
        screen=tr("Gambar 1 adalah layar Manor Lords saat ini. Gambar 2 dan 3 adalah bar atas yang diperbesar.",
                  "Image 1 is the current Manor Lords screen. Images 2 and 3 are the top bar, enlarged.")
        if images else tr("Kamu tidak melihat layarnya, hanya data berikut.", "You can't see the screen, only the data below."),
        state=coach.describe_state(state) or tr("(tidak terbaca)", "(not readable)"),
        region=coach.describe_region(region_name, region),
        analysis=strategy.as_text(state, region) if region else tr("(wilayah belum dikenal)", "(region not known yet)"),
        texts=bullets(texts[:30]),
        candidates=bullets(f"{a.title}: {a.body}" for a in coach.advise(state, region)[:4]),
        recent=bullets(recent),
    )
    return parse_tip(provider.chat(model, prompt, images, style()).text)


def book_tip(last_shown: dict[str, int], state: dict, allow_repeat: bool) -> dict | None:
    """The next built-in tip that fits the current stage of the game."""
    fitting = [t for t in tips() if coach.book_fits(t["id"], state)]
    for tip in fitting:
        if tip["id"] not in last_shown:
            return tip
    return min(fitting, key=lambda t: last_shown[t["id"]]) if allow_repeat and fitting else None


def answer(
    provider: Provider, model: str, question: str, past: list[dict], images: list[bytes], state: dict,
    region_name: str = "", region: Region | None = None,
) -> str:
    """past: earlier questions and answers, oldest first."""
    parts = []
    if past:
        parts.append(tr("Percakapan sebelumnya:", "Earlier conversation:") + "\n" + "\n".join(
            f"{tr('Pemain', 'Player')}: {p['question']}\n{tr('Kamu', 'You')}: {p['body']}" for p in past))
    if state:
        parts.append(tr("Keadaan desa pemain yang terakhir terbaca:\n", "The player's village as last read:\n") + coach.describe_state(state))
    if region_name:
        parts.append(tr("Wilayah pemain:\n", "The player's region:\n") + coach.describe_region(region_name, region))
    if region:
        parts.append(tr("Penilaian yang sudah diperiksa, pakai ini sebagai pegangan:\n", "Checked assessment, base your answer on this:\n") + strategy.as_text(state, region))
    if images:
        parts.append(tr("Gambar terlampir adalah layar game pemain yang terakhir diambil.", "The attached images are the player's latest game screen."))
    parts.append(tr(*prompts.HONEST))
    parts.append(tr("Jawab singkat dalam teks biasa tanpa markdown.\n\nPertanyaan pemain: ", "Answer briefly in plain text without markdown.\n\nThe player's question: ") + question)
    return provider.chat(model, "\n\n".join(parts), images, style()).text.strip()
