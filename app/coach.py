"""Advice from the village state read off the screen. No AI, so it appears instantly.

Each rule names the number it saw, the reason, and the next step.
Sources: guides at gamingroute.com (0.8.117), sevenswords.uk (Oct 2026), Epic Games, PCGamesN.
"""

from dataclasses import dataclass

from .lang import tr
from .screen import LABELS, MONTHS
from .store import Region

URGENT = 80  # from here up, shown right away without waiting for the AI
MONTH_NAMES = [("Januari", "January"), ("Februari", "February"), ("Maret", "March"), ("April", "April"), ("Mei", "May"),
               ("Juni", "June"), ("Juli", "July"), ("Agustus", "August"), ("September", "September"),
               ("Oktober", "October"), ("November", "November"), ("Desember", "December")]


@dataclass
class Advice:
    id: str
    priority: int
    title: str
    body: str


def month_of(state: dict) -> int | None:
    """1-12, or None when the date can't be read."""
    name = state.get("date", "").split(" ")[0]
    return MONTHS.index(name) + 1 if name in MONTHS else None


def families(state: dict) -> int | None:
    if "unassigned" in state and "assigned" in state:
        return state["unassigned"] + state["assigned"]
    return None


def describe_state(state: dict) -> str:
    return "\n".join(f"- {tr(*label)}: {state[key]}" for key, label in LABELS.items() if key in state)


RESOURCE_NAMES = {"berries": ("beri", "berries"), "animals": ("hewan buruan", "wild animals"), "fish": ("ikan", "fish"),
                  "stone": ("batu", "stone"), "iron": ("besi", "iron"), "clay": ("tanah liat", "clay"), "salt": ("garam", "salt")}
AMOUNTS = {"unknown": ("belum diketahui", "unknown"), "none": ("tidak ada", "none"), "normal": ("ada", "present"),
           "rich": ("melimpah", "rich")}


def resource_name(key: str) -> str:
    return tr(*RESOURCE_NAMES[key])


def describe_region(name: str, region: Region | None) -> str:
    if not region:
        name = name or tr("tidak terbaca", "not readable")
        return tr(f"- Nama: {name}\n- Sumber daya dan bangunan belum diisi pemain",
                  f"- Name: {name}\n- The player hasn't filled in resources and buildings")
    nothing = tr("tidak ada", "none")
    resources = ", ".join(f"{resource_name(k)} {tr(*AMOUNTS[v])}" for k, v in region.resources.model_dump().items())
    built = ", ".join(region.built) or tr("belum ada yang tercatat", "nothing on record")
    lines = [tr(f"- Nama: {name}", f"- Name: {name}"), tr(f"- Sumber daya: {resources}", f"- Resources: {resources}"),
             tr(f"- Sudah dibangun: {built}", f"- Built: {built}")]
    if region.building:
        lines.append(tr("- Sedang dibangun: ", "- Under construction: ") + ", ".join(region.building))
    if region.house_level:
        lines.append(tr("- Level rumah tertinggi yang terlihat: ", "- Highest house level seen: ") + str(region.house_level))
    if region.exports or region.imports:
        exports, imports = ", ".join(region.exports) or nothing, ", ".join(region.imports) or nothing
        lines.append(tr(f"- Sedang diekspor: {exports}. Sedang diimpor: {imports}", f"- Exporting: {exports}. Importing: {imports}"))
    if region.note:
        lines.append(tr("- Catatan pemain: ", "- Player's note: ") + region.note)
    return "\n".join(lines)


def advise(state: dict, region: Region | None = None) -> list[Advice]:
    """All advice that fits the current state, most important first."""
    rules = (_housing, _workers, _fuel, _food, _approval, _water, _season, _strategy)
    found = [a for rule in rules for a in rule(state, region)] if state else []
    return sorted(found, key=lambda a: -a.priority)


def _housing(s: dict, region: Region | None):
    space = s.get("living_space")
    if space is None:
        return
    planned = s.get("planned_space", 0)
    homeless = -space
    water = (tr("Letakkan di dekat sumur dan menempel ke jalan.", "Place it near your well and along a road.")
             if _has(region, "Well") else
             tr("Letakkan di tepi jalan, dekat area biru tempat sumur bisa dibangun. Buka menu bangun, lalu pilih Underground Water di kanan untuk melihat areanya.",
                "Place it along a road, near the blue area where a well can go. Open the build menu and pick Underground Water on the right to see it."))
    timber = tr(f" Kayumu sekarang {s['timber']}.", f" You have {s['timber']} timber.") if "timber" in s else ""
    if homeless > 0 and planned == 0:
        yield Advice(
            "tanpa-rumah", 95, tr(f"{homeless} keluarga belum punya rumah", f"{homeless} families have no home"),
            tr("Bangun rumah lewat menu Burgage Plot. ", "Build homes with the Burgage Plot menu. ") + water + timber,
        )
    elif homeless > planned:
        short = homeless - planned
        yield Advice(
            "rumah-kurang", 88, tr(f"Rumah masih kurang untuk {short} keluarga", f"Still short of homes for {short} families"),
            tr(f"{homeless} keluarga belum punya rumah, dan yang sedang dibangun hanya cukup untuk {planned}. "
               "Tambah Burgage Plot lagi jika kayunya ada. ",
               f"{homeless} families have no home, and there is only room for {planned} under construction. "
               "Add more Burgage Plots if you have the timber. ") + water + timber,
        )
    elif homeless > 0:
        yield Advice(
            "rumah-cukup", 45, tr("Rumah untuk semua sedang dibangun", "Homes for everyone are being built"),
            tr("Jumlahnya sudah pas. Sisakan keluarga bebas sampai selesai, karena merekalah yang membangun dan menuntun sapi pengangkut kayu.",
               "That is the right number. Keep some families free until they are done, since they do the building and lead the ox that hauls timber."),
        )


def _workers(s: dict, region: Region | None):
    total = families(s)
    if not total:
        return
    free, busy = s["unassigned"], s["assigned"]
    if free == 0:
        building = s.get("living_space", 0) < 0 or s.get("planned_space", 0) > 0
        yield Advice(
            "tanpa-tukang", 86 if building else 55, tr("Semua keluarga sedang bekerja", "Every family is busy"),
            tr("Tidak ada keluarga bebas untuk membangun. Jika ada pembangunan yang berhenti, bebaskan satu keluarga dari pekerjaan yang paling bisa ditunda.",
               "No family is free to build. If construction has stalled, free one family from the work that can best wait."),
        )
    elif busy == 0:
        first = (tr("Klik Logging Camp dan isi 1 keluarga", "Click the Logging Camp and assign 1 family")
                 if _has(region, "Logging Camp") else
                 tr("Begitu Logging Camp selesai, klik bangunannya dan isi 1 keluarga",
                    "Once the Logging Camp is finished, click it and assign 1 family"))
        yield Advice(
            "semua-nganggur", 84, tr(f"{free} keluarga belum punya pekerjaan", f"{free} families have no work"),
            first + tr(" supaya kayu terus masuk. Biarkan sisanya bebas dulu untuk membangun.",
                       " so timber keeps coming in. Leave the rest free to build for now."),
        )
    elif free >= 2 and region:
        from . import strategy  # strategy uses functions from this file

        step = next((p for p in strategy.plan(s, region)[1:] if not p.done), None)
        if step:
            yield Advice(
                "bagi-kerja", 60, tr(f"{free} keluarga bebas, ini yang cocok untuk wilayahmu", f"{free} free families: what suits your region"),
                f"{step.title}. {step.why} " + tr("Sisakan 1 keluarga bebas untuk membangun.", "Keep 1 family free to build."),
            )
    elif free >= 2 and total <= 8:
        yield Advice(
            "bagi-kerja", 60, tr(f"Masih ada {free} keluarga bebas", f"{free} families are still free"),
            tr("Klik bangunan yang sudah jadi, lalu isi 1 keluarga supaya mulai bekerja. Sisakan minimal 1 keluarga bebas, karena merekalah yang membangun.",
               "Click a finished building and assign 1 family so it starts working. Keep at least 1 family free, since they do the building."),
        )


def _fuel(s: dict, region: Region | None):
    fuel, month = s.get("fuel"), month_of(s)
    if fuel is None or month is None:
        return
    name = tr(*MONTH_NAMES[month - 1])
    if month in (12, 1, 2) and fuel < 20:
        yield Advice(
            "bakar-dingin", 92, tr(f"Kayu bakar tinggal {fuel} di musim dingin", f"Only {fuel} firewood left in winter"),
            tr("Pemakaiannya sekarang dua kali lipat. Tambah keluarga di Woodcutter's Lodge, atau beli lewat Trading Post jika sudah punya.",
               "Usage is doubled now. Assign more families to the Woodcutter's Lodge, or buy some through a Trading Post if you have one."),
        )
    elif month in (9, 10, 11) and fuel < 40:
        yield Advice(
            "bakar-gugur", 82, tr(f"Kayu bakar baru {fuel}, musim dingin sudah dekat", f"Only {fuel} firewood and winter is close"),
            tr(f"Sekarang {name}, dan pemakaian menjadi dua kali lipat mulai Desember. Menambah keluarga di Woodcutter's Lodge sekarang lebih mudah daripada nanti.",
               f"It is {name}, and usage doubles from December. Adding a family to the Woodcutter's Lodge is easier now than later."),
        )
    elif fuel == 0:
        yield Advice(
            "bakar-nol", 70, tr("Kayu bakar masih 0", "Firewood is still 0"),
            tr("Woodcutter's Lodge sudah ada, jadi periksa apakah ada keluarga yang bekerja di sana dan kayunya cukup.",
               "You have a Woodcutter's Lodge, so check that a family works there and that it has enough wood.")
            if _has(region, "Woodcutter's Lodge") else
            tr(f"Pada bulan {name} ini belum darurat, tetapi rumah akan membutuhkannya. Setelah kayu dari Logging Camp lancar, "
               "Woodcutter's Lodge dengan 1 keluarga bisa mulai mengumpulkan stok untuk musim dingin.",
               f"Not urgent in {name}, but your homes will need it. Once timber flows from the Logging Camp, "
               "a Woodcutter's Lodge with 1 family can start stocking up for winter."),
        )


def _food(s: dict, region: Region | None):
    months, food = s.get("supplies_months"), s.get("food")
    if months is None or months > 3:
        return
    stock = tr(f"Makanan sekarang {food}. ", f"You have {food} food. ") if food is not None else ""
    step = _food_step(region, winter=month_of(s) in (12, 1, 2))
    yield Advice("persediaan", 90 if months <= 1 else 75,
                 tr(f"Persediaan hanya cukup untuk {months} bulan", f"Supplies only last {months} months"), stock + step)


def _has(region: Region | None, building: str) -> bool:
    return bool(region and building in region.built)


def _food_step(region: Region | None, winter: bool) -> str:
    """Food sources that really exist in this region, rich ones first."""
    food = {k: getattr(region.resources, k) if region else "unknown" for k in ("berries", "animals", "fish")}
    if not any(v in ("normal", "rich") for v in food.values()):
        if all(v == "none" for v in food.values()):
            return tr("Wilayahmu tidak punya beri, hewan, atau ikan yang tercatat. "
                      "Kebun di halaman belakang rumah atau pembelian lewat Trading Post bisa menjadi jalan keluar.",
                      "Your region has no berries, animals, or fish on record. "
                      "Backyard gardens or buying through a Trading Post can help.")
        return tr("Cari ikon beri atau tapak hewan di peta, lalu bangun Forager Hut atau Hunting Camp di dekatnya. "
                  "Dua jenis makanan juga membantu rumah naik level.",
                  "Look for a berry or paw icon on the map, then build a Forager Hut or Hunting Camp nearby. "
                  "Two kinds of food also help houses level up.")
    sources = [(k, b) for k, b in (("berries", "Forager Hut"), ("animals", "Hunting Camp"), ("fish", "Fishing Hut"))
               if food[k] in ("normal", "rich") and not (winter and k == "berries")]
    sources.sort(key=lambda kb: getattr(region.resources, kb[0]) != "rich")
    for key, building in sources:
        if building in region.building:
            return tr(f"{building} sedang dibangun. Begitu selesai, isi 1 keluarga supaya mulai menghasilkan.",
                      f"The {building} is under construction. Once finished, assign 1 family so it starts producing.")
        if building not in region.built:
            is_rich = getattr(region.resources, key) == "rich"
            name = resource_name(key)
            extra = tr(" Petik sebelum musim dingin, karena setelah itu tidak bisa.",
                       " Pick them before winter, because you can't after that.") if key == "berries" else ""
            return tr(f"Wilayahmu punya {name}{' yang melimpah' if is_rich else ''}. Bangun {building} di dekatnya dan isi 1 keluarga.{extra}",
                      f"Your region has {'rich ' if is_rich else ''}{name}. Build a {building} nearby and assign 1 family.{extra}")
    if sources:
        return tr(f"{sources[0][1]} sudah ada, jadi coba tambah keluarga di sana atau periksa apakah pekerjanya masih ada.",
                  f"You already have a {sources[0][1]}, so try adding a family there or check that it is still staffed.")
    return tr("Beri tidak bisa dipetik pada musim dingin. Beli makanan lewat Trading Post jika sudah punya.",
              "Berries can't be picked in winter. Buy food through a Trading Post if you have one.")


def _approval(s: dict, region: Region | None):
    approval = s.get("approval")
    if approval is None or approval >= 50:
        return
    reason = (tr("Kemungkinan penyebabnya keluarga tanpa rumah, jadi mulailah dari Burgage Plot.",
                 "Families without a home are the likely cause, so start with a Burgage Plot.")
              if s.get("living_space", 0) < 0 else
              tr("Klik satu rumah dan lihat kebutuhan yang belum terpenuhi. Biasanya soal makanan, kayu bakar, atau lapak pasar.",
                 "Click a house and look for unmet needs. It is usually food, firewood, or market stalls."))
    yield Advice("approval", 85 if approval < 35 else 72,
                 tr(f"Approval turun menjadi {approval}%", f"Approval is down to {approval}%"),
                 tr("Titik netralnya 50%. ", "Neutral is 50%. ") + reason)


def _water(s: dict, region: Region | None):
    """Only when the player has filled in their buildings, so it never suggests a well that already exists."""
    if region and not _has(region, "Well") and "Well" not in region.building:
        yield Advice(
            "sumur", 62, tr("Sudah punya sumur?", "Do you have a well?"),
            tr("Rumah memerlukan air. Buka menu bangun, pilih Underground Water di kanan, lalu letakkan Well di area biru dekat rumah. "
               "Satu sumur cukup untuk satu wilayah. Jika sudah ada, tandai di halaman Wilayahku.",
               "Homes need water. Open the build menu, pick Underground Water on the right, then place a Well in the blue area near your homes. "
               "One is enough for a region. If you already have one, tick it on the My region page."),
        )


def _strategy(s: dict, region: Region | None):
    """The next big step, only once basic needs are safe."""
    from . import strategy  # strategy uses functions from this file

    if not region:
        return
    if strategy.bandits_near(region):
        yield Advice("bandit", 78, tr("Ada bandit di sekitar wilayahmu", "Bandits near your region"), strategy.bandit_advice(s))
    for v in strategy.review(s, region):
        if v.status == "fix" and v.trade:
            yield Advice(f"dagang-{v.title}", 72, tr(f"{v.title} sebaiknya ditinjau", f"{v.title}: worth a second look"), v.why)
    if not strategy.trade_blockers(s, region):
        step = next((p for p in strategy.plan(s, region) if not p.done), None)
        if step:
            yield Advice(f"rencana-{step.title}", 52, step.title, step.why)


def _season(s: dict, region: Region | None):
    month, total = month_of(s), families(s) or 0
    stores = [("Granary", tr("Granary menyimpan makanan.", "The Granary keeps food.")),
              ("Storehouse", tr("Storehouse menyimpan bahan dan kayu bakar.", "The Storehouse keeps materials and firewood."))]
    missing = [text for building, text in stores if not _has(region, building)]
    if month in (3, 4, 5, 6) and total <= 6 and missing:
        yield Advice(
            "gudang", 50, tr("Barang awalmu sudah aman?", "Are your starting goods safe?"),
            " ".join([tr("Barang yang tergeletak di luar bisa rusak terkena hujan.", "Goods left outside can be ruined by rain."),
                      *missing, tr("Tiap bangunan memerlukan 1 keluarga.", "Each building needs 1 family.")]),
        )
    if month in (9, 10) and total >= 8:
        yield Advice(
            "panen", 65, tr("Jika punya ladang, ini waktunya panen", "If you have fields, it is harvest time"),
            tr("Hasil tanaman yang belum dipanen pada bulan Oktober turun sedikit demi sedikit. Menambah keluarga di Farmhouse untuk sementara bisa membantu.",
               "Crops left unharvested in October lose yield bit by bit. Temporarily adding families to the Farmhouse can help."),
        )
    if month in (10, 11):
        yield Advice(
            "siap-dingin", 58, tr("Musim dingin mulai Desember", "Winter starts in December"),
            tr("Periksa dua angka sebelum menambah bangunan besar: makanan dan kayu bakar. Beri tidak bisa dipetik pada musim dingin.",
               "Check two numbers before adding large buildings: food and firewood. Berries can't be picked in winter."),
        )


# Built-in tips that only help at a certain stage or month: id -> (minimum families, months).
BOOK_TIMING = {
    "level2": (5, None), "makanan": (5, None), "approval": (5, None), "panen": (8, (8, 9, 10)),
    "beri": (0, (3, 4, 5, 6, 7, 8, 9, 10, 11)), "kayubakar": (0, (6, 7, 8, 9, 10, 11)),
}


def book_fits(tip_id: str, state: dict) -> bool:
    minimum, months = BOOK_TIMING.get(tip_id, (0, None))
    total, month = families(state), month_of(state)
    if total is not None and total < minimum:
        return False
    return not (months and month and month not in months)
