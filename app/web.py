"""Local server for the web page. Only reachable from this PC."""

import json
import threading
import time
from pathlib import Path
from typing import Literal, get_args

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import advisor, providers, scout, screen, strategy
from .engine import Engine
from .lang import tr
from .store import Amount, Building, Good, Region, Resources, Settings


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    with_screenshot: bool = False


class Rating(BaseModel):
    rating: Literal["", "good", "bad"]
    comment: str = Field("", max_length=500)


class RegionForm(BaseModel):
    """Player input. base_built: buildings shown when the form was opened, so newly recorded ones are not lost."""
    resources: Resources
    fertility: Literal["unknown", "good", "medium", "poor"]
    built: list[Building]
    base_built: list[Building] = []
    exports: list[Good]
    imports: list[Good]
    note: str = Field("", max_length=300)
    base_resources: Resources | None = None
    new: bool = False  # adding. If the assistant already recorded it, the two are merged
    rename: str = Field("", max_length=60)


class GameName(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class Answer(BaseModel):
    name: str
    amount: Amount


class IconName(BaseModel):
    name: Literal["fish", "salt", "clay", "iron", "bandits", "ignore"]


class ModelChoice(BaseModel):
    provider: str
    model: str = Field(min_length=1)


class NewProvider(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,40}$")
    base_url: str = Field(pattern=r"^https?://\S+$")
    api_key: str = ""
    edit: bool = False  # editing an existing one. An empty api_key keeps the old key


def labelled(state: dict) -> list[dict]:
    return [{"label": tr(*label), "value": state[key]} for key, label in screen.LABELS.items() if key in state]


def create_app(engine: Engine) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    store = engine.store
    files = threading.Lock()  # providers.json and test results

    # Other sites in the browser must not use this server: the Host must be local, and a custom
    # header forces a CORS check that is never granted.
    @app.middleware("http")
    async def same_site_only(request: Request, call_next):
        if request.method not in ("GET", "HEAD") and request.headers.get("x-assistant") != "1":
            return JSONResponse({"detail": "Refused."}, 403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-cache"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"  # other sites can't embed the screenshots
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.exception_handler(providers.ProviderError)
    async def provider_error(_: Request, e: providers.ProviderError):
        return JSONResponse({"detail": str(e)}, 400)

    def get_provider(name: str) -> providers.Provider:
        provider = providers.load_providers().get(name)
        if not provider:
            raise providers.ProviderError(tr(f"Provider '{name}' tidak ada.", f"There is no provider '{name}'."))
        return provider

    @app.get("/api/status")
    def status():
        active = None
        try:
            provider, model = providers.get_active()
            active = {"provider": provider.name, "model": model}
        except providers.ProviderError:
            pass
        usable = engine.active_model()
        latest = store.history("tip", 1)
        return {
            "game_active": engine.game_active,
            "busy": engine.busy,
            "notice": " ".join(filter(None, (store.warning, engine.notice))),
            "active": active,
            "region": engine.region_name,
            "region_known": engine.region is not None,
            "new_game": engine.new_game_noticed,
            "to_confirm": len(engine.region.pending if engine.region else {}) + len(engine.icons.waiting()),
            "ai_ready": usable is not None,
            "vision": bool(usable and usable[2]),
            "reading": labelled(engine.state),
            "reading_age": round(time.time() - engine.state_at) if engine.state else None,
            "screenshot_age": round(time.time() - engine.last_capture_at) if engine.last_images else None,
            "ai_calls_today": store.ai_calls_today(),
            "settings": store.settings,
            "latest_tip": latest[0]["id"] if latest else 0,
        }

    @app.put("/api/settings")
    def put_settings(settings: Settings):
        store.save_settings(settings)
        return settings

    @app.get("/api/region/{name}")
    def get_region(name: str):
        return store.region(name) or Region()

    @app.put("/api/region/{name}")
    def put_region(name: str, form: RegionForm):
        if not 1 <= len(name) <= 60:
            raise providers.ProviderError(tr("Nama wilayah harus 1 sampai 60 huruf.", "The region name must be 1 to 60 characters."))

        if form.rename and form.rename != name:
            if not store.rename_region(name, form.rename):
                raise providers.ProviderError(tr(f"Gagal mengganti nama. Mungkin {form.rename} sudah ada.", f"Could not rename. {form.rename} may already exist."))
            engine.region_changed(name, form.rename)
            name = form.rename

        def change(region: Region) -> Region:
            base = form.base_resources or region.resources
            changed = {k for k, v in form.resources if v != getattr(base, k)}
            removed = set(form.base_built) - set(form.built)
            built = [b for b in get_args(Building) if b in form.built or (b in region.built and b not in removed)]
            return region.model_copy(update={
                **{k: v for k, v in form.model_dump(include={"fertility", "exports", "imports", "note"}).items()
                   if not form.new or v not in ("unknown", "", [])},
                "resources": region.resources.model_copy(update={k: getattr(form.resources, k) for k in changed}),
                "built": built,
                "building": [b for b in region.building if b not in built],
                "auto": [k for k in region.auto if k not in changed],
                "pending": {k: v for k, v in region.pending.items() if k not in changed
                            and not (k == "pickaxe" and changed & {"iron", "clay", "salt"})},
            })

        saved = store.update_region(name, change)
        if not engine.region:
            engine.region_name = name
        return saved

    @app.delete("/api/region/{name}")
    def delete_region(name: str):
        if not store.delete_region(name):
            raise providers.ProviderError(tr("Wilayah itu sudah tidak ada.", "That region no longer exists."))
        engine.region_changed(name)
        return {"ok": True}

    @app.get("/api/regions")
    def regions():
        """All regions in the chosen game."""
        found = [(name, store.region(name)) for name in store.region_names()]
        return {"active": engine.region_name,
                "regions": [{"name": name, "reading": labelled(r.state), **r.model_dump(exclude={"state"})}
                            for name, r in found if r]}

    @app.post("/api/region/{name}/confirm")
    def confirm(name: str, answer: Answer):
        """The player's answer about something seen but uncertain. "pickaxe" is answered with the kind of mine."""
        if answer.name not in Resources.model_fields:
            raise providers.ProviderError(tr("Sumber daya itu tidak dikenal.", "Unknown resource."))

        def change(region: Region) -> Region:
            region = region.model_copy(deep=True)
            setattr(region.resources, answer.name, answer.amount)
            region.pending.pop(answer.name, None)
            if answer.name in strategy.MINED:
                region.pending.pop("pickaxe", None)
            return region

        return store.update_region(name, change)

    @app.get("/api/games")
    def games():
        engine.new_game_noticed = False  # the player has seen the list
        return store.games()

    @app.post("/api/games")
    def new_game():
        engine.choose_game(None)
        return store.games()

    @app.put("/api/games/{game_id}")
    def use_game(game_id: int):
        if not engine.choose_game(game_id):
            raise providers.ProviderError(tr("Permainan itu tidak ada.", "That game does not exist."))
        return store.games()

    @app.put("/api/games/{game_id}/name")
    def rename_game(game_id: int, form: GameName):
        if not form.name.strip() or not store.rename_game(game_id, form.name.strip()):
            raise providers.ProviderError(tr("Nama itu tidak bisa dipakai.", "That name can't be used."))
        return store.games()

    @app.delete("/api/games/{game_id}")
    def delete_game(game_id: int):
        was_active = store.games()["active"] == game_id
        if not store.delete_game(game_id):
            raise providers.ProviderError(tr("Permainan itu sudah tidak ada.", "That game no longer exists."))
        if was_active:
            engine.forget()
        return store.games()

    @app.get("/api/icons")
    def icons():
        return engine.icons.waiting()

    @app.get("/api/icons/{icon_id}")
    def icon(icon_id: int):
        path = engine.icons.path(icon_id)
        return FileResponse(path, media_type="image/png") if path else JSONResponse({"detail": tr("Gambarnya sudah tidak ada.", "The image is gone.")}, 404)

    @app.post("/api/icons/{icon_id}")
    def name_icon(icon_id: int, answer: IconName):
        amount = engine.icons.answer(icon_id, answer.name)
        if not amount:
            raise providers.ProviderError(tr("Ikon ini sudah dijawab.", "This icon was already answered."))
        if engine.region_name and answer.name != "ignore" and (amount != "luar" or answer.name == "bandits"):
            seen = scout.Sighting(icons={answer.name: amount}, named={answer.name} - {"bandits"})
            store.update_region(engine.region_name, lambda region: scout.merge(region, seen))
        return {"ok": True}

    @app.post("/api/region/{name}/no-bandits")
    def no_bandits(name: str):
        return store.update_region(name, lambda region: region.model_copy(update={"bandits_at": ""}))

    @app.get("/api/strategy")
    def get_strategy(game: int = 0, region: str = ""):
        """View only: the game being recorded does not change. Empty means the one in use."""
        games = store.games()
        by_id = {g["id"]: g for g in games["games"]}
        shown = by_id.get(game) or by_id[games["active"]]
        current = shown["id"] == games["active"]
        names = shown["regions"]
        name = region if region in names else engine.region_name if current else (names or [""])[-1]
        about = {"region": name, "game": shown["name"], "game_id": shown["id"], "active_game": games["active"],
                 "active_region": engine.region_name if current else "", "regions": names,
                 "games": [{"id": g["id"], "name": g["name"]} for g in games["games"]]}
        notes = store.region(name, shown["id"])
        if not notes:
            return {**about, "ready": False}
        live = current and name == engine.region_name
        state, at = engine.known_state() if live else (notes.state, notes.state_at)
        return {**about, "ready": True, "state_at": at, **strategy.report(state, notes)}

    @app.get("/api/history/{kind}")
    def history(kind: Literal["tip", "question"]):
        rows = store.history(kind)
        games = {g["id"]: g["name"] for g in store.games()["games"]}
        for row in rows:
            row["game"] = games.get(row["game"], "") if len(games) > 1 else ""
            row["reading"] = labelled(json.loads(row.pop("state") or "{}"))
        return rows

    @app.put("/api/history/tip/{tip_id}/rating")
    def rate(tip_id: int, r: Rating):
        if not store.rate(tip_id, r.rating, r.comment.strip()):
            raise providers.ProviderError(tr("Saran ini sudah dihapus.", "This advice was already deleted."))
        return r

    @app.get("/api/shots/{tip_id}")
    def shot(tip_id: int, small: bool = False):
        path = store.shot_path(tip_id, small)
        if not path.is_file():
            return JSONResponse({"detail": tr("Gambarnya sudah tidak ada.", "The image is gone.")}, 404)
        return FileResponse(path, media_type="image/jpeg")

    @app.delete("/api/history/{kind}")
    def clear_history(kind: Literal["tip", "question"]):
        store.clear(kind)
        return {"ok": True}

    @app.delete("/api/history/{kind}/{row_id}")
    def delete_history(kind: Literal["tip", "question"], row_id: int):
        if not store.delete(kind, row_id):
            raise providers.ProviderError(tr("Ini sudah dihapus.", "This was already deleted."))
        return {"ok": True}

    @app.post("/api/ask")
    def ask(q: Question):
        return engine.ask(q.question.strip(), q.with_screenshot)

    @app.post("/api/preview")
    def preview():
        engine.show(next(t for t in advisor.tips() if t["id"] == "halaman"), None)
        return {"ok": True}

    @app.get("/api/models")
    def models():
        active = providers.load_config().get("active") or {}
        results = providers.load_results()
        rows, sources = [], []
        for provider in providers.load_providers().values():
            error = ""
            try:
                for model in provider.list_models():
                    result = results.get(provider.name, {}).get(model)
                    rows.append({
                        "provider": provider.name,
                        "model": model,
                        "result": providers.describe(result) if result else "",
                        "active": active == {"provider": provider.name, "model": model},
                    })
            except providers.ProviderError as e:
                error = str(e)
            sources.append({"name": provider.name, "base_url": provider.base_url, "error": error})
        return {"models": rows, "providers": sources}

    @app.post("/api/models/use")
    def use_model(choice: ModelChoice):
        get_provider(choice.provider)
        with files:
            providers.set_active(choice.provider, choice.model)
        engine.model_changed()
        return {"ok": True}

    @app.post("/api/models/test")
    def test_model(choice: ModelChoice):
        result = providers.test_vision(get_provider(choice.provider), choice.model)
        with files:
            providers.save_result(choice.provider, choice.model, result)
        engine.model_changed()
        return {"result": providers.describe(result)}

    @app.post("/api/providers")
    def add_provider(p: NewProvider):
        with files:
            old = providers.load_providers().get(p.name)
            if old and not p.edit:
                raise providers.ProviderError(tr(f"Provider {p.name} sudah ada. Pakai tombol Ubah.", f"Provider {p.name} already exists. Use the Edit button."))
            providers.add_provider(p.name, p.base_url, p.api_key.strip() or (old.api_key if old else ""))
        return {"ok": True}

    @app.delete("/api/providers/{name}")
    def delete_provider(name: str):
        get_provider(name)
        with files:
            providers.remove_provider(name)
        return {"ok": True}

    app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))
    return app
