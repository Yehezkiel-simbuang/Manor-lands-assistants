import itertools
import json
import re
import sqlite3
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from app import advisor, capture, coach, engine, lang, providers, scout, screen, strategy
from app import store as store_module
from app.store import Region, Settings, Store
from app.web import create_app


SHOTS = Path(__file__).parent / "shots"
CALM = {"unassigned": 2, "assigned": 8, "living_space": 1, "livestock": 2, "supplies_months": 9,
        "approval": 60, "food": 200, "fuel": 90, "date": "Jun 3"}
START = {"unassigned": 5, "assigned": 0, "living_space": -5, "livestock": 1, "supplies_months": 2,
         "approval": 50, "food": 20, "fuel": 0, "date": "Mar 4"}


FORM = {"fertility": "unknown", "built": [], "exports": [], "imports": []}


class FakeProvider(providers.Provider):
    reply = '{"tip": {"title": "Kayu bakar", "body": "Stok tipis."}}'

    def chat(self, model, prompt, images=(), system=""):
        self.last = (prompt, images)
        if isinstance(self.reply, Exception):
            raise self.reply
        return providers.Reply(self.reply, model, {})


class AppTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(lang.use, "id")
        self.store = Store(Path(tmp.name))
        self.shown = []
        self.state = dict(CALM)
        self.engine = engine.Engine(self.store, lambda entry, rect: self.shown.append(entry))
        self.provider = FakeProvider("p", "http://p/v1")
        self.vision = {"p": {"m": {"vision": True, "small_text": True, "error": ""}}}
        for target, name, value in [
            (capture, "game_rect", lambda: (0, 0, 1920, 1080)),
            (capture, "grab_game", lambda: Image.new("RGB", (1920, 1080), "gray")),
            (screen, "read_state", lambda img: dict(self.state)),
            (screen, "read_region_name", lambda img: "Nusslohe"),
            (screen, "read_texts", lambda img: ["Logging Camp"]),
            (providers, "get_active", lambda: (self.provider, "m")),
            (providers, "load_results", lambda: self.vision),
        ]:
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(
            create_app(self.engine), base_url="http://127.0.0.1", headers={"X-Assistant": "1"}
        )

    def test_broken_games_file_is_kept_and_reported(self):
        folder = self.store.folder
        self.store.save_region("Desa", Region(note="penting"))
        broken = (folder / "games.json").read_text(encoding="utf-8")[:-20]
        (folder / "games.json").write_text(broken, encoding="utf-8")
        store = Store(folder)
        store.save_region("Baru", Region())
        copies = list(folder.glob("games.broken-*.json"))
        self.assertEqual([c.read_text(encoding="utf-8") for c in copies], [broken])
        self.assertIn(copies[0].name, store.warning)
        self.assertEqual(store.region_names(), ["Baru"])
        self.assertEqual(Store(folder).warning, "")

    def test_one_broken_region_does_not_take_the_others(self):
        folder = self.store.folder
        self.store.save_region("Desa", Region(note="penting"))
        data = json.loads((folder / "games.json").read_text(encoding="utf-8"))
        data["games"][0]["regions"]["Rusak"] = {"fertility": "ngawur"}
        (folder / "games.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.store.region("Desa").note, "penting")
        self.assertEqual(self.store.region_names(), ["Desa"])
        self.assertEqual(len(list(folder.glob("games.broken-*.json"))), 1)

    def test_broken_file_is_not_overwritten_when_the_copy_fails(self):
        path = self.store.folder / "games.json"
        path.write_text("{rusak", encoding="utf-8")
        with patch.object(store_module.shutil, "copy2", side_effect=OSError), self.assertRaises(OSError):
            self.store.save_region("Baru", Region())
        self.assertEqual(path.read_text(encoding="utf-8"), "{rusak")

    def test_ai_tip_is_shown_saved_and_not_repeated(self):
        self.engine.make_tip(requested=False)
        self.assertEqual(self.shown[0]["title"], "Kayu bakar")
        self.assertEqual(len(self.store.history("tip")), 1)
        self.engine.make_tip(requested=False)
        self.assertIn("- Kayu bakar", self.provider.last[0])

    def test_nothing_important_stays_silent_unless_requested(self):
        self.provider.reply = '{"tip": null}'
        self.engine.make_tip(requested=False)
        self.assertEqual(self.shown, [])
        self.engine.make_tip(requested=True)
        self.assertEqual(len(self.shown), 2)  # the waiting box, then the advice

    def test_urgent_screen_advice_skips_ai(self):
        self.state = dict(START)
        entry = self.engine.make_tip(requested=True)
        self.assertEqual(entry["title"], "5 keluarga belum punya rumah")
        self.assertEqual(self.store.ai_calls_today(), 0)

    def test_pressing_again_gives_the_next_advice(self):
        self.state, self.vision = dict(START), {}
        ids = [self.engine.make_tip(requested=True)["tip_id"] for _ in range(5)]
        self.assertEqual(len(set(ids)), 5)
        self.assertEqual(ids[:2], ["tanpa-rumah", "semua-nganggur"])

    def test_ai_failure_is_reported_and_rested(self):
        self.provider.reply = providers.ProviderError("limit habis")
        self.assertIsNotNone(self.engine.make_tip(requested=True))
        self.assertIn("limit habis", self.engine.notice)
        self.engine.make_tip(requested=True)
        self.assertEqual(self.store.ai_calls_today(), 1)
        self.engine.model_changed()
        self.engine.make_tip(requested=True)
        self.assertEqual(self.store.ai_calls_today(), 2)

    def test_text_model_gets_numbers_but_no_images(self):
        self.vision = {"p": {"m": {"vision": False, "small_text": False, "error": ""}}}
        self.engine.make_tip(requested=True)
        prompt, images = self.provider.last
        self.assertEqual(images, [])
        self.assertIn("Makanan: 200", prompt)

    def test_broken_or_untested_model_is_not_used(self):
        for results in ({}, {"p": {"m": {"vision": False, "error": "404"}}}):
            self.vision = results
            self.engine.make_tip(requested=True)
        self.assertEqual(self.store.ai_calls_today(), 0)

    def test_menu_screen_stays_silent_on_interval(self):
        self.state, self.vision = {}, {}
        self.assertIsNone(self.engine.make_tip(requested=False))
        self.assertIsNotNone(self.engine.make_tip(requested=True))

    def test_reads_real_game_bar(self):
        common = {"living_space": -5, "livestock": 1, "supplies_months": 2, "approval": 50, "public_order": 90,
                  "fuel": 0, "goods": 20}
        expected = {
            "bar_a.png": {**common, "unassigned": 5, "assigned": 0, "construction": 36, "food": 20},
            "bar_b.png": {**common, "unassigned": 3, "assigned": 2, "construction": 31, "food": 19,
                          "planned_space": 2, "wealth": 50},
        }
        self.doCleanups()  # use the real reader
        for name, want in expected.items():
            img = Image.open(SHOTS / name).convert("RGB")
            for size in ((1920, 1080), (2560, 1440), (3840, 2160)):
                state = screen.read_state(img.resize(size, Image.Resampling.BICUBIC))
                self.assertLessEqual(want.items(), state.items(), (name, size))
            self.assertEqual(screen.read_region_name(img), "Nusslohe")
        build = screen.read_state(Image.open(SHOTS / "bar_build.png").convert("RGB"))
        self.assertLessEqual({"timber": 4, "planks": 0, "stone": 20, "tools": 9}.items(), build.items())
        self.assertNotIn("food", build)  # the build menu must not be read as normal stock
        self.assertEqual(screen.read_state(Image.new("RGB", (1920, 1080), "gray")), {})

    def test_advice_follows_season_and_housing(self):
        ids = lambda **change: [a.id for a in coach.advise({**START, **change})]
        self.assertIn("rumah-kurang", ids(planned_space=2))
        self.assertIn("rumah-cukup", ids(planned_space=5))
        self.assertIn("bakar-dingin", ids(date="Jan 2"))
        self.assertIn("bakar-gugur", ids(date="Oct 2"))
        self.assertFalse(coach.book_fits("panen", START))
        self.assertEqual(coach.advise({}), [])

    def test_region_changes_food_advice(self):
        food = lambda region: next(a.body for a in coach.advise(START, region) if a.id == "persediaan")
        berries = Region(resources={"berries": "rich", "animals": "normal"})
        self.assertIn("beri yang melimpah. Bangun Forager Hut", food(berries))
        self.assertIn("Hunting Camp", food(berries.model_copy(update={"built": ["Forager Hut"]})))
        self.assertIn("Cari ikon beri", food(Region()))
        self.assertIn("tidak punya beri", food(Region(resources=dict.fromkeys(("berries", "animals", "fish"), "none"))))
        well = lambda r: "sumur" in [a.id for a in coach.advise(START, r)]
        self.assertEqual([well(None), well(Region()), well(Region(built=["Well"]))], [False, True, False])
        self.assertIn("area biru", coach.advise(START)[0].body)
        stored = Region(built=["Granary", "Storehouse"])
        self.assertNotIn("gudang", [a.id for a in coach.advise(START, stored)])

    def test_region_is_saved_per_name_and_reaches_ai(self):
        body = FORM | {"resources": {"fish": "rich"}, "note": "fokus dagang"}
        self.assertEqual(self.client.put("/api/region/Nusslohe", json=body).status_code, 200)
        self.assertEqual(self.client.get("/api/region/Lain").json()["resources"]["fish"], "unknown")
        self.engine.make_tip(requested=True)
        self.assertIn("ikan melimpah", self.provider.last[0])
        self.assertIn("fokus dagang", self.provider.last[0])

    def test_tip_keeps_what_was_seen_and_can_be_rated(self):
        tip_id = self.engine.make_tip(requested=True)["id"]
        row = self.client.get("/api/history/tip").json()[0]
        self.assertIn({"label": "Makanan", "value": 200}, row["reading"])
        self.assertEqual((row["region"], row["shot"], row["rating"]), ("Nusslohe", "1", ""))
        for url in (f"/api/shots/{tip_id}", f"/api/shots/{tip_id}?small=true"):
            self.assertEqual(self.client.get(url).headers["content-type"], "image/jpeg")
        rate = lambda i, value: self.client.put(f"/api/history/tip/{i}/rating", json={"rating": value, "comment": " salah "})
        self.assertEqual(rate(tip_id, "bad").status_code, 200)
        self.assertEqual((rate(tip_id, "x").status_code, rate(999, "bad").status_code), (422, 400))
        row = self.client.get("/api/history/tip").json()[0]
        self.assertEqual((row["rating"], row["comment"]), ("bad", "salah"))
        self.client.delete("/api/history/tip")
        self.assertEqual(self.client.get(f"/api/shots/{tip_id}").status_code, 404)

    def test_old_shots_are_dropped_but_history_stays(self):
        with patch.object(store_module, "KEEP_SHOTS", 2):
            ids = [self.store.add("tip", "b", "s", img=Image.new("RGB", (64, 36)))["id"] for _ in range(3)]
        self.assertEqual([self.store.shot_path(i).exists() for i in ids], [False, True, True])
        self.assertEqual([r["shot"] for r in self.store.history("tip")], ["1", "1", ""])

    def test_history_from_older_version_still_opens(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = sqlite3.connect(Path(tmp) / "history.db")
            db.execute("CREATE TABLE history (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, kind TEXT, "
                       "question TEXT, title TEXT, body TEXT, source TEXT, tip_id TEXT)")
            db.execute("INSERT INTO history VALUES (1, '2026-12-01T10:00:00', 'tip', '', 'lama', 'b', 's', '')")
            db.commit()
            db.close()
            row = Store(Path(tmp)).history("tip")[0]
            self.assertEqual((row["title"], row["shot"], row["rating"]), ("lama", "", ""))

    def test_scout_recognises_real_map_icons(self):
        img = Image.open(SHOTS / "map_icons.png").convert("RGB")
        want = {("berries", True), ("stone", False), ("pickaxe", True), ("animals", False)}
        for size in ((1920, 1080), (2560, 1440), (1600, 900)):
            found = scout.find_icons(img.resize(size, Image.Resampling.BICUBIC))
            self.assertEqual({(name, crown) for name, _, _, crown, _ in found}, want, size)

    def test_unknown_icon_is_asked_once_then_remembered(self):
        img = Image.open(SHOTS / "map_icons.png").convert("RGB")
        book = self.engine.icons
        with patch.object(scout, "ICON_NAMES", scout.ICON_NAMES[:3]), patch.object(scout, "_templates", lambda t=scout._templates(): t[:3]):
            scout.look(img, [], "Nusslohe", book)
            self.assertEqual(book.waiting(), [])  # seen once is not enough
            for _ in range(3):
                scout.look(img, [], "Nusslohe", book)
            waiting = self.client.get("/api/icons").json()
            self.assertEqual([w["amount"] for w in waiting], ["normal"])
            url = f"/api/icons/{waiting[0]['id']}"
            self.assertEqual(self.client.get(url).headers["content-type"], "image/png")
            self.engine.region_name = "Nusslohe"
            self.assertEqual(self.client.post(url, json={"name": "fish"}).status_code, 200)
            self.assertEqual(self.client.post(url, json={"name": "fish"}).status_code, 400)
            self.assertEqual(self.store.region("Nusslohe").resources.fish, "normal")
            self.assertEqual(scout.look(img, [], "Nusslohe", book).icons.get("fish"), "normal")
            self.assertEqual(book.waiting(), [])

    def test_neighbour_icons_are_not_mine(self):
        img = Image.open(SHOTS / "map_border.jpg").convert("RGB")
        self.assertEqual(len([i for i in scout.find_icons(img) if i[0] == "stone"]), 3)  # two of them belong to a neighbour
        border = scout._border(img)
        outside = {(n, x // 100) for n, x, y, _, _ in scout.find_icons(img) if scout._outside(border, x, y)}
        self.assertEqual(outside, {("stone", 3), ("stone", 16)})
        self.assertEqual(scout.look(img, [], "Nusslohe").icons,
                         {"berries": "rich", "stone": "normal", "pickaxe": "rich", "animals": "normal"})

    def test_new_game_does_not_inherit_the_old_region(self):
        self.store.save_region("Nusslohe", Region(resources={"berries": "rich"}, built=["Logging Camp"]))
        self.engine.region_name = "Nusslohe"
        self.state = {**START, "unassigned": 2, "assigned": 3}
        self.engine.scan()
        self.assertEqual(len(self.store.games()["games"]), 1)  # still the same game
        self.state = dict(START)
        self.engine.scan()
        self.assertEqual(self.store.games()["active"], 2)
        self.assertEqual(self.engine.region.resources.berries, "unknown")
        self.assertTrue(self.client.get("/api/status").json()["new_game"])
        # a wrong detection can be undone, and is not split off again
        self.client.put("/api/games/1")
        self.engine.scan()
        self.assertEqual(self.engine.region.resources.berries, "rich")
        self.assertEqual(self.client.put("/api/games/99").status_code, 400)

    def test_zoomed_in_keeps_what_was_seen_before(self):
        self.store.save_region("Nusslohe", Region(resources={"berries": "rich", "stone": "normal"}, built=["Well"]))
        before = self.store.region("Nusslohe")
        self.engine.scan()  # a plain image with no visible icons
        after = self.store.region("Nusslohe")
        self.assertEqual((after.resources, after.built), (before.resources, before.built))

    def test_notes_from_before_games_are_kept(self):
        (self.store.folder / "regions.json").write_text('{"Lama": {"resources": {"fish": "rich"}}}', encoding="utf-8")
        self.assertEqual(self.store.region("Lama").resources.fish, "rich")
        self.store.new_game()
        self.assertEqual(self.store.region_names(), [])
        self.store.use_game(1)
        self.assertEqual(self.store.region_names(), ["Lama"])

    def test_second_region_never_writes_into_the_first(self):
        self.store.save_region("Nusslohe", Region(built=["Well"], state={"assigned": 8}))
        self.engine.region_name = "Nusslohe"
        self.state = dict(START)  # a new region also starts with 5 families
        with patch.object(screen, "read_region_name", lambda img: "Goldhof"):
            self.engine.scan()
            self.assertEqual(self.store.region("Nusslohe").state, {"assigned": 8})
            self.engine.scan()
        self.assertEqual(self.engine.region_name, "Goldhof")
        self.assertEqual(self.store.region("Goldhof").state["unassigned"], 5)
        self.assertEqual(len(self.store.games()["games"]), 1)

    def test_region_can_be_added_renamed_and_deleted(self):
        add = lambda name, **more: self.client.put(f"/api/region/{name}", json={**FORM, "resources": {}, **more})
        self.assertEqual(add("Nusslohe", new=True).status_code, 200)
        add("Goldhof", new=True)
        self.assertEqual(self.engine.region_name, "Nusslohe")  # editing another region doesn't change the active one
        self.assertEqual(add("Nusslohe", rename="Goldhof").status_code, 400)
        add("Nusslohe", rename="Nussloch")
        self.assertEqual(self.engine.region_name, "Nussloch")
        self.client.delete("/api/region/Nussloch")
        listed = self.client.get("/api/regions").json()
        self.assertEqual(([r["name"] for r in listed["regions"]], listed["active"]), (["Goldhof"], "Goldhof"))

    def test_adding_a_region_the_assistant_just_recorded_merges_both(self):
        self.store.save_region("Kargewiger", Region(resources={"stone": "rich"}, auto=["stone"], pending={"pickaxe": "normal"},
                                                    note="dekat sungai", state={"food": 20}))
        res = self.client.put("/api/region/Kargewiger", json={**FORM, "new": True, "base_resources": {},
                                                              "resources": {"fish": "rich", "iron": "normal"}})
        self.assertEqual(res.status_code, 200)
        saved = self.store.region("Kargewiger")
        self.assertEqual((saved.resources.stone, saved.resources.fish, saved.resources.iron), ("rich", "rich", "normal"))
        self.assertEqual((saved.note, saved.state, saved.pending), ("dekat sungai", {"food": 20}, {}))

    def test_old_notes_file_does_not_linger(self):
        self.store.new_game()
        old = self.store.folder / "regions.json"
        old.write_text('{"Lama": {}}', encoding="utf-8")
        Store(self.store.folder)
        self.assertFalse(old.exists())

    def test_saving_the_form_keeps_what_was_seen_meanwhile(self):
        self.store.save_region("Nusslohe", Region(resources={"berries": "rich"}, auto=["berries"]))
        self.client.put("/api/region/Nusslohe", json={**FORM, "resources": {"fish": "normal"}, "base_resources": {}})
        saved = self.store.region("Nusslohe").resources
        self.assertEqual((saved.berries, saved.fish), ("rich", "normal"))

    def test_games_can_be_renamed_and_deleted(self):
        self.store.save_region("Nusslohe", Region())
        self.client.post("/api/games")
        self.client.put("/api/games/2/name", json={"name": "Coba lagi"})
        self.assertEqual(self.client.get("/api/games").json()["games"][1]["name"], "Coba lagi")
        self.assertEqual(self.client.delete("/api/games/2").json()["active"], 1)
        self.assertEqual(self.engine.region_name, "Nusslohe")
        left = self.client.delete("/api/games/1").json()
        self.assertEqual([g["regions"] for g in left["games"]], [[]])
        self.assertEqual(self.client.delete("/api/games/99").status_code, 400)

    def test_one_tip_can_be_deleted_with_its_picture(self):
        img = Image.new("RGB", (64, 36))
        first, second = [self.store.add("tip", "isi", "x", title=t, img=img)["id"] for t in "ab"]
        self.assertEqual(self.client.delete(f"/api/history/question/{first}").status_code, 400)
        self.client.delete(f"/api/history/tip/{first}")
        self.assertEqual([t["id"] for t in self.store.history("tip")], [second])
        self.assertFalse(self.store.shot_path(first).exists())
        self.assertTrue(self.store.shot_path(second).exists())

    def test_editing_a_provider_keeps_its_key(self):
        file = self.store.folder / "providers.json"
        real_load, real_add = providers.load_providers, providers.add_provider
        with patch.object(providers, "load_providers", lambda: real_load(file)), \
                patch.object(providers, "add_provider", lambda *a: real_add(*a, file)):
            send = lambda **p: self.client.post("/api/providers", json={"name": "x", "base_url": "http://a/v1", **p})
            send(api_key="rahasia")
            self.assertEqual(send(api_key="lain").status_code, 400)
            self.assertEqual(send(base_url="http://b/v1", edit=True).status_code, 200)
            saved = real_load(file)["x"]
            self.assertEqual((saved.base_url, saved.api_key), ("http://b/v1", "rahasia"))

    def test_strategy_stays_within_the_chosen_game(self):
        self.store.save_region("Nusslohe", Region(resources={"berries": "rich"}, state=CALM))
        self.store.save_region("Goldhof", Region(state=START))
        self.engine.region_name = "Nusslohe"
        get = lambda region="": self.client.get("/api/strategy", params={"region": region}).json()
        self.assertEqual((get()["region"], get()["game"]), ("Nusslohe", "Permainan 1"))
        self.assertNotEqual(get("Goldhof")["review"], get()["review"])
        self.client.post("/api/games")
        self.assertFalse(get("Nusslohe")["ready"])  # regions from another game are not judged
        other = self.client.get("/api/strategy", params={"game": 1, "region": "Goldhof"}).json()
        self.assertEqual((other["ready"], other["region"], other["active_game"]), (True, "Goldhof", 2))
        self.assertEqual(self.store.games()["active"], 2)  # view only
        self.client.put("/api/games/1")
        self.assertTrue(get("Nusslohe")["ready"])

    def test_deleting_a_game_takes_its_history_along(self):
        img = Image.new("RGB", (64, 36))
        (self.store.folder / "regions.json").write_text('{"Nusslohe": {}, "Goldhof": {}}', encoding="utf-8")
        mine = self.store.add("tip", "isi", "x", region="Nusslohe", img=img)["id"]
        other = self.store.add("tip", "isi", "x", region="Goldhof", img=img)["id"]
        self.store.add("question", "isi", "x")
        self.client.post("/api/games")
        self.assertEqual(self.store.history("question", this_game=True), [])  # old conversation is not carried over
        new = self.store.add("tip", "isi", "x", region="Nusslohe", img=img)["id"]
        self.client.put("/api/games/1")
        self.client.delete("/api/region/Nusslohe")
        self.assertEqual([t["id"] for t in self.store.history("tip")], [new, other])
        self.client.delete("/api/games/1")
        self.assertEqual([t["id"] for t in self.store.history("tip")], [new])
        self.assertEqual(self.store.history("question"), [])
        self.assertEqual([self.store.shot_path(i).exists() for i in (mine, other, new)], [False, False, True])
        self.assertFalse((self.store.folder / "regions.json").exists())

    def test_hovering_names_the_mine(self):
        region = Region(pending={"pickaxe": "rich"})
        region = scout.merge(region, scout.read_events(["Iron Deposit"], "Nusslohe"))
        self.assertEqual((region.resources.iron, region.pending), ("rich", {}))
        self.assertEqual(scout.read_events(["Iron Parts", "Clay", "Fishes"], "Nusslohe").named, set())

    def test_bandits_give_advice_for_this_village(self):
        region = scout.merge(Region(), scout.read_events(["A bandit camp has been spotted"], "Nusslohe"))
        tip = next(a for a in coach.advise(START, region) if a.id == "bandit")
        self.assertIn("Keluargamu baru 5", tip.body)
        self.assertNotIn("bandit", [a.id for a in coach.advise(START, Region())])

    def test_known_region_never_gets_generic_tips(self):
        self.store.save_region("Nusslohe", Region(resources={"berries": "rich"}))
        self.state, self.vision = dict(START), {}
        book = {t["id"] for t in advisor.TIPS}
        ids = [self.engine.make_tip(requested=True)["tip_id"] for _ in range(12)]
        self.assertFalse(book & set(ids) - {"gudang"})
        self.assertIsNone(self.engine.make_tip(requested=False))

    def test_scout_reads_buildings_only_with_proof(self):
        read = lambda *lines: scout.read_events(list(lines), "Nusslohe")
        self.assertEqual(read("p Construction finished. (Woodcutter's Lodge)").built, {"Woodcutter's Lodge"})
        self.assertEqual(read("Construction finished. (Burgage Plot (Level 1))").house_level, 1)
        self.assertEqual(read("Logging Camp", "Nusslohe", "WORKERS").built, {"Logging Camp"})
        waiting = read("Hunting Camp", "Nusslohe", "Construction Priority")
        self.assertEqual((waiting.built, waiting.building), (set(), {"Hunting Camp"}))
        self.assertEqual(read("Hunting Camp", "Place", "Rotate").built, set())  # a card in the build menu
        self.assertEqual(read("Logging Camp", "Wilayah Lain").built, set())

    def test_scout_never_overrides_the_player(self):
        seen = scout.Sighting(icons={"fish": "normal", "pickaxe": "rich", "stone": "normal"})
        seen.icons["animals"] = "rich"
        region = scout.merge(Region(resources={"animals": "none"}), seen)
        self.assertEqual((region.resources.animals, region.resources.stone), ("none", "normal"))
        self.assertEqual(region.pending, {"pickaxe": "rich", "animals": "rich"})
        self.assertEqual(scout.merge(Region(resources={"iron": "rich"}), seen).pending.get("pickaxe"), None)

    def test_strategy_judges_known_things_and_admits_the_rest(self):
        status = lambda state, region: {v.title: v.status for v in strategy.review(state, region)}
        iron = Region(resources={"iron": "rich", "stone": "normal"}, built=["Trading Post"],
                      exports=["Iron Slab", "Rubble Stone", "Shoes"], imports=["Iron Ore"])
        got = status(CALM, iron)
        self.assertEqual([got[k] for k in ("Ekspor Iron Slab", "Ekspor Rubble Stone", "Ekspor Shoes", "Impor Iron Ore")],
                         ["ok", "fix", "unknown", "fix"])
        self.assertEqual(status({}, Region())["Rumah"], "unknown")
        self.assertEqual(strategy.trades({}, Region()), [])  # unknown region: don't guess
        self.assertTrue(strategy.trade_blockers(START, iron))
        self.assertEqual(strategy.trade_blockers(CALM, iron), [])
        self.assertIn("BELUM DIKETAHUI", strategy.as_text({}, Region()))

    def test_form_keeps_buildings_noticed_meanwhile(self):
        self.store.save_region("Nusslohe", Region(built=["Logging Camp", "Well"], pending={"pickaxe": "rich"}))
        body = FORM | {"resources": {"iron": "rich"}, "built": ["Granary"], "base_built": ["Logging Camp"]}
        region = self.client.put("/api/region/Nusslohe", json=body).json()
        self.assertEqual((region["built"], region["pending"]), (["Granary", "Well"], {}))
        self.assertEqual(self.client.get("/api/strategy").json()["ready"], True)

    def test_every_page_sentence_has_a_translation(self):
        static = Path("app/static")
        source = (static / "en.js").read_text(encoding="utf-8")
        english = json.loads(source[source.index("{"):source.rindex("}") + 1])
        script = (static / "app.js").read_text(encoding="utf-8")
        wanted = {json.loads(m) for m in re.findall(r'\btr\(("(?:[^"\\]|\\.)*")', script)}
        wanted |= set(re.findall(r"\btr\('([^']*)'", script))

        class Page(HTMLParser):
            skip = False

            def handle_starttag(self, tag, attrs):
                self.skip = tag in ("script", "option")
                wanted.update(v for k, v in attrs if k in ("aria-label", "title", "placeholder"))

            def handle_endtag(self, tag):
                self.skip = False

            def handle_data(self, data):
                if data.strip() and not self.skip:
                    wanted.add(data.strip())

        Page().feed((static / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(wanted - set(english), set())
        self.assertEqual(set(english) - wanted, set(), "terjemahan yang tidak dipakai lagi")
        for key, text in english.items():
            self.assertEqual(sorted(re.findall(r"\{\w+\}", key)), sorted(re.findall(r"\{\w+\}", text)), key)

    def test_advice_never_mixes_languages(self):
        indonesian = re.compile(r"\b(yang|dan|untuk|di|dari|belum|tidak|sudah|kamu|jika|dengan|keluarga|rumah|wilayah|ada)\b", re.I)
        slang = re.compile(r"\b(gak|nggak|cuma|bikin|kasih|ngawur|gimana|the|and|your|with)\b", re.I)
        amounts = ["unknown", "none", "normal", "rich"]
        regions = [Region(resources=dict.fromkeys(store_module.Resources.model_fields, a), built=b, exports=e, imports=i, fertility=f)
                   for a, (b, e, i), f in itertools.product(
                       amounts, [([], [], []), (["Well", "Logging Camp", "Trading Post", "Mining Pit"], ["Iron Ore", "Berries"], ["Tools", "Planks"])],
                       ["unknown", "good", "poor"])]
        states = [{}, CALM, START, {**CALM, "food": 5, "fuel": 2, "date": "Dec 1", "approval": 20},
                  {**CALM, "date": "Oct 1", "unassigned": 0}]
        for language, wrong in [("id", slang), ("en", indonesian)]:
            lang.use(language)
            for state, region in itertools.product(states, regions):
                texts = [x for a in coach.advise(state, region) for x in (a.title, a.body)]
                texts += [strategy.as_text(state, region), coach.describe_region("Nusslohe", region), coach.describe_state(state),
                          json.dumps(strategy.report(state, region), ensure_ascii=False), strategy.bandit_advice(state)]
                for text in texts:
                    self.assertIsNone(wrong.search(text), (language, text))
            for tip in advisor.tips():
                self.assertIsNone(wrong.search(f"{tip['title']} {tip['body']} {tip['source']}"), tip)

    def test_language_choice_reaches_the_ai_and_is_remembered(self):
        settings = {**self.client.get("/api/status").json()["settings"], "language": "en"}
        self.assertEqual(self.client.put("/api/settings", json=settings).json()["language"], "en")
        self.assertEqual(self.client.get("/api/regions").status_code, 200)
        self.provider.reply = "Build a well."
        self.client.post("/api/ask", json={"question": "What now?", "with_screenshot": False})
        self.assertIn("The player's question: What now?", self.provider.last[0])
        self.assertNotIn("Pertanyaan pemain", self.provider.last[0])
        lang.use("id")
        self.assertEqual(Store(self.store.folder).settings.language, "en")
        self.assertEqual(lang.tr("satu", "one"), "one")
        self.assertEqual(self.client.put("/api/settings", json={**settings, "language": "xx"}).status_code, 422)

    def test_waiting_for_the_ai_is_visible(self):
        during = []

        def slow(*args, **kwargs):
            during.append([e["title"] for e in self.shown])
            self.engine.make_tip(requested=True)  # pressed again while waiting
            return providers.Reply(FakeProvider.reply, "m", {})

        with patch.object(self.provider, "chat", slow):
            self.engine.make_tip(requested=True)
        self.assertEqual(during, [["Sedang menyiapkan saran"]])
        self.assertEqual([e["title"] for e in self.shown], ["Sedang menyiapkan saran"] * 2 + ["Kayu bakar"])
        self.assertEqual(len(self.store.history("tip")), 1)

    def test_tip_finished_while_away_appears_on_return(self):
        def leave(*args, **kwargs):
            capture.game_rect = lambda: None
            return providers.Reply(FakeProvider.reply, "m", {})

        with patch.object(self.provider, "chat", leave):
            self.engine.make_tip(requested=False)
        self.assertEqual(self.shown, [])
        capture.game_rect = lambda: (0, 0, 1920, 1080)
        self.engine._show_held()
        self.engine._show_held()
        self.assertEqual([e["title"] for e in self.shown], ["Kayu bakar"])

    def test_silent_when_game_inactive(self):
        with patch.object(capture, "game_rect", lambda: None):
            self.engine.make_tip(requested=True)
        self.assertEqual((self.shown, self.store.history("tip")), ([], []))

    def test_daily_limit(self):
        self.store.save_settings(Settings(daily_limit=1))
        self.assertTrue(self.store.reserve_ai_call())
        self.assertFalse(self.store.reserve_ai_call())

    def test_parse_tip(self):
        self.assertEqual(
            advisor.parse_tip('Oke {x}\n```json\n{"tip":{"title":"a","body":"b"}}\n```'), {"title": "a", "body": "b"}
        )
        self.assertIsNone(advisor.parse_tip('{"tip": null}'))
        for bad in ("halo", '{"tip": "x"}', '{"tip": {"title": ""}}'):
            with self.assertRaises(providers.ProviderError):
                advisor.parse_tip(bad)

    def test_capture_helpers(self):
        self.assertTrue(capture.is_game_exe(r"D:\Steam\ManorLords\Binaries\Win64\ManorLords-Win64-Shipping.exe"))
        self.assertFalse(capture.is_game_exe(r"C:\Program Files\Google\Chrome\chrome.exe"))
        self.assertEqual(len(capture.prepare(Image.new("RGB", (2560, 1440), "gray"))), 3)
        with self.assertRaises(capture.CaptureError):
            capture.check_visible(Image.new("RGB", (800, 600)))

    def test_hotkeys(self):
        self.assertEqual(engine.parse_hotkey("F8"), (0x4000, 0x77))
        self.assertEqual(engine.parse_hotkey("Ctrl+Shift+S"), (0x4006, ord("S")))

    def test_web_flow(self):
        self.provider.reply = "Butuh gereja."
        res = self.client.post("/api/ask", json={"question": "Kenapa?"})
        self.assertEqual(res.json()["body"], "Butuh gereja.")
        self.assertEqual(self.client.get("/api/history/question").json()[0]["question"], "Kenapa?")
        self.client.delete("/api/history/question")
        self.assertEqual(self.client.get("/api/history/question").json(), [])
        new = {**Settings().model_dump(), "trigger": "interval", "interval_seconds": 60}
        self.assertEqual(self.client.put("/api/settings", json=new).status_code, 200)
        self.assertEqual(self.client.get("/api/status").json()["settings"]["interval_seconds"], 60)
        self.assertEqual(self.client.put("/api/settings", json={**new, "interval_seconds": 1}).status_code, 422)
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_other_sites_are_blocked(self):
        self.assertEqual(self.client.post("/api/preview", headers={"X-Assistant": ""}).status_code, 403)
        self.assertEqual(self.client.get("/api/status", headers={"Host": "evil.com"}).status_code, 400)

    def test_api_key_never_reaches_browser(self):
        p = FakeProvider("p", "http://p/v1", "rahasia")
        with patch.object(providers, "load_providers", lambda: {"p": p}), patch.object(p, "list_models", lambda: ["m"]):
            self.assertNotIn("rahasia", self.client.get("/api/models").text)


if __name__ == "__main__":
    unittest.main()
