"""Judges a region and builds strategy advice from what is really known.

Ground rules: unknowns are reported as "can't be judged yet", never guessed. Prices are never stated,
because they change between versions and are already shown at the Trading Post.
"""

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

from .coach import families, month_of, resource_name
from .lang import tr
from .store import Region

# Sources are shown to the player, so every claim can be checked. Each is (Indonesian, English).
IRON = ("Panduan besi guides-factory (versi 0.8.117)", "guides-factory iron guide (version 0.8.117)")
MONEY = ("Panduan uang guides-factory (Agustus 2026)", "guides-factory money guide (August 2026)")
ATLAS = ("manorlordsguide.com (versi 0.8.100)", "manorlordsguide.com (version 0.8.100)")
OLD = ("Panduan tahun 2024, mungkin sudah berubah", "2024 guide, may be outdated")
PATCH = ("Catatan patch 0.7.972, mungkin sudah berubah", "Patch notes 0.7.972, may be outdated")
GUIDE = ("Panduan gamingroute (versi 0.8.117)", "gamingroute guide (version 0.8.117)")
SCREEN = ("Terbaca dari layarmu", "Read from your screen")
OURS = ("Pertimbangan asisten, bukan aturan game", "The assistant's own judgement, not a game rule")
BANDITS = ("Pengalaman pemain di Steam dan Twinfinite, jumlahnya bisa berbeda di versimu",
           "Player reports on Steam and Twinfinite, numbers may differ in your version")

FOOD = [("berries", "Forager Hut"), ("animals", "Hunting Camp"), ("fish", "Fishing Hut")]
MINED = ("iron", "clay", "salt")


def bandits_near(region: Region) -> bool:
    """Seen within the last hour of play."""
    if not region.bandits_at:
        return False
    return datetime.now() - datetime.fromisoformat(region.bandits_at) < timedelta(hours=1)


def bandit_advice(s: dict) -> str:
    text = tr("Kamp bandit bisa mencuri barangmu, dan pencurian baru berhenti jika kampnya dibubarkan. ",
              "A bandit camp can steal your goods, and the theft only stops once the camp is cleared. ")
    total = families(s)
    if total is not None and total < 12:
        return text + tr(
            f"Keluargamu baru {total}, sedangkan pemain lain biasanya memakai 12 sampai 20 prajurit. "
            "Jadi, jangan dilawan dulu. Pilihannya adalah menyewa mercenary jika Treasury cukup.",
            f"You only have {total} families, while other players usually bring 12 to 20 soldiers. "
            "So don't fight them yet. Hiring mercenaries is an option if your Treasury allows it.")
    return text + tr(
        "Pemain lain biasanya memakai 12 sampai 20 prajurit. Periksa dulu jumlah milisi dan senjatamu di menu tentara.",
        "Other players usually bring 12 to 20 soldiers. Check your militia and weapons in the army menu first.")


@dataclass
class Verdict:
    status: str  # ok, better, fix, unknown
    title: str
    why: str
    source: tuple[str, str]
    trade: bool = False  # judges the player's exports or imports


@dataclass
class Step:
    title: str
    why: str
    source: tuple[str, str]
    done: bool = False


@dataclass
class Trade:
    good: str
    action: str  # export, import, hold
    why: str
    source: tuple[str, str]


def has(region: Region, key: str) -> bool:
    return getattr(region.resources, key) in ("normal", "rich")


def rich(region: Region, key: str) -> bool:
    return getattr(region.resources, key) == "rich"


def region_has_unnamed_mine(region: Region) -> bool:
    return region.pending.get("pickaxe") == "rich"


def trade_blockers(state: dict, region: Region) -> list[str]:
    """Basic needs that should be settled before thinking about trade."""
    blockers = []
    if (homeless := -state.get("living_space", 0)) > 0:
        blockers.append(tr(f"{homeless} keluarga belum punya rumah", f"{homeless} families have no home"))
    if "supplies_months" in state and state["supplies_months"] <= 3:
        months = state["supplies_months"]
        blockers.append(tr(f"persediaan hanya cukup {months} bulan", f"supplies only last {months} months"))
    if state.get("fuel") == 0:
        blockers.append(tr("kayu bakar masih 0", "firewood is still 0"))
    return blockers


def review(state: dict, region: Region) -> list[Verdict]:
    """A judgement of what the player has done so far."""
    out = []
    if bandits_near(region):
        out.append(Verdict("fix", tr("Ada bandit di sekitar", "Bandits nearby"), bandit_advice(state), BANDITS))
    out += [*_review_basics(state, region), *_review_food(state, region), *_review_trade(state, region)]
    order = {"fix": 0, "better": 1, "ok": 2, "unknown": 3}
    return sorted(out, key=lambda v: order[v.status])


def _review_basics(s: dict, r: Region):
    if "living_space" not in s:
        yield Verdict("unknown", tr("Rumah", "Housing"),
                      tr("Angka tempat tinggal belum terbaca dari layar.",
                         "The living space number hasn't been read from the screen yet."), SCREEN)
    elif (homeless := -s["living_space"]) > 0:
        planned = s.get("planned_space", 0)
        if planned >= homeless:
            yield Verdict("ok", tr("Rumah untuk semua sedang dibangun", "Homes for everyone are being built"),
                          tr(f"{homeless} keluarga belum punya rumah, dan yang sedang dibangun cukup untuk {planned}.",
                             f"{homeless} families have no home, and there is room for {planned} under construction."), SCREEN)
        else:
            progress = (tr(f"dan yang sedang dibangun hanya cukup untuk {planned}.",
                           f"and there is only room for {planned} under construction.") if planned else
                        tr("dan tidak ada rumah baru yang sedang dibangun.", "and no new homes are under construction."))
            yield Verdict("fix", tr("Rumah belum cukup", "Not enough homes"),
                          tr(f"{homeless} keluarga belum punya rumah, {progress} Dahulukan ini sebelum bangunan produksi lain.",
                             f"{homeless} families have no home, {progress} Do this before any other production building."), SCREEN)
    else:
        yield Verdict("ok", tr("Semua keluarga punya rumah", "Every family has a home"),
                      tr(f"Sisa tempat tinggal {s['living_space']}.", f"Spare living space: {s['living_space']}."), SCREEN)

    total = families(s)
    if total is None:
        yield Verdict("unknown", tr("Pembagian kerja", "Work assignment"),
                      tr("Jumlah keluarga belum terbaca dari layar.",
                         "The number of families hasn't been read from the screen yet."), SCREEN)
    elif s["unassigned"] == 0:
        yield Verdict("fix", tr("Semua keluarga sudah ditugaskan", "Every family is assigned"),
                      tr("Tidak ada keluarga bebas untuk membangun, jadi pembangunan berhenti. Bebaskan satu keluarga.",
                         "No family is free to build, so construction stops. Free up one family."), SCREEN)
    elif s["assigned"] == 0:
        yield Verdict("fix", tr("Belum ada yang bekerja", "Nobody is working yet"),
                      tr(f"{total} keluarga masih bebas semua. Isi Logging Camp dulu.",
                         f"All {total} families are still unassigned. Staff the Logging Camp first."), SCREEN)
    else:
        yield Verdict("ok", tr("Ada keluarga bebas untuk membangun", "Some families are free to build"),
                      tr(f"{s['assigned']} bekerja, {s['unassigned']} bebas.",
                         f"{s['assigned']} working, {s['unassigned']} free."), SCREEN)

    if "Logging Camp" in r.built:
        yield Verdict("ok", tr("Logging Camp sudah ada", "You have a Logging Camp"),
                      tr("Hampir semua bangunan memerlukan kayu, jadi ini langkah awal yang tepat.",
                         "Almost every building needs timber, so this is the right first step."), ATLAS)
    if s.get("fuel") == 0:
        if "Woodcutter's Lodge" in r.built:
            yield Verdict("fix", tr("Kayu bakar masih 0", "Firewood is still 0"),
                          tr("Woodcutter's Lodge sudah ada, jadi periksa apakah sudah diisi keluarga.",
                             "You have a Woodcutter's Lodge, so check that a family is assigned to it."), SCREEN)
        else:
            yield Verdict("fix", tr("Belum ada kayu bakar", "No firewood yet"),
                          tr("Woodcutter's Lodge belum tercatat. Stok kayu bakar perlu dikumpulkan sebelum Desember.",
                             "No Woodcutter's Lodge on record. Firewood needs to pile up before December."), SCREEN)
    if "approval" in s and s["approval"] < 50:
        reason = (tr("Kemungkinan karena masih ada keluarga tanpa rumah.", "Probably because some families have no home.")
                  if s.get("living_space", 0) < 0 else
                  tr("Klik rumah untuk melihat kebutuhan yang kurang.", "Click a house to see what it is missing."))
        yield Verdict("fix", f"Approval {s['approval']}%",
                      tr("Di bawah titik netral 50%. ", "Below the neutral 50%. ") + reason, SCREEN)


def key_is_winter_berry(key: str, s: dict) -> bool:
    return key == "berries" and month_of(s) in (12, 1, 2)


def _review_food(s: dict, r: Region):
    used = [(k, b) for k, b in FOOD if b in r.built or b in r.building]
    richest = next(((k, b) for k, b in FOOD if rich(r, k)), None)
    for key, building in used:
        if getattr(r.resources, key) == "none":
            name = resource_name(key)
            yield Verdict("fix", tr(f"{building} tanpa sumbernya", f"{building} without its resource"),
                          tr(f"Menurut catatanmu, wilayah ini tidak punya {name}. Periksa lagi catatannya, atau pindahkan keluarganya.",
                             f"According to your notes this region has no {name}. Check the notes, or move that family."), SCREEN)
    if richest and not any(k == richest[0] for k, _ in used):
        name, building = resource_name(richest[0]), richest[1]
        later = tr(" Panennya mulai musim semi.", " Picking starts in spring.") if key_is_winter_berry(richest[0], s) else ""
        if used:
            yield Verdict("better", tr(f"{name.capitalize()} yang melimpah belum dimanfaatkan", f"Rich {name} not used yet"),
                          tr(f"{used[0][1]} tidak salah. Namun, {name} di wilayahmu melimpah, jadi {building} cocok menjadi sumber makanan utama.{later}",
                             f"The {used[0][1]} isn't wrong. But your region is rich in {name}, so a {building} fits better as the main food source.{later}"), SCREEN)
        else:
            yield Verdict("fix", tr("Belum ada sumber makanan yang tercatat", "No food source on record"),
                          tr(f"Wilayahmu kaya {name}. Bangun {building} di dekatnya.{later}",
                             f"Your region is rich in {name}. Build a {building} nearby.{later}"), SCREEN)
    elif used:
        yield Verdict("ok", tr(f"{used[0][1]} sesuai dengan wilayahmu", f"The {used[0][1]} fits your region"),
                      tr("Sumber makanannya memang ada di sini.", "Its food source is available here."), SCREEN)


def _review_trade(s: dict, r: Region):
    """Only judges goods the player has ticked."""
    if not r.exports and not r.imports:
        yield Verdict("unknown", tr("Ekspor dan impormu", "Your exports and imports"),
                      tr("Asisten belum tahu apa yang kamu jual dan beli. Centang di halaman Wilayahku.",
                         "The assistant doesn't know what you sell and buy yet. Tick them on the My region page."), SCREEN)
        return
    if "Trading Post" not in r.built:
        yield Verdict("fix", tr("Trading Post belum tercatat", "No Trading Post on record"),
                      tr("Ekspor dan impor memerlukan Trading Post yang diisi minimal 1 keluarga.",
                         "Exports and imports need a Trading Post staffed by at least 1 family."), MONEY)
    if both := ", ".join(sorted(set(r.exports) & set(r.imports))):
        yield Verdict("better", tr(f"{both} dijual sekaligus dibeli", f"{both} both sold and bought"),
                      tr("Selisih harga beli dan jual biasanya merugikan. Pilih salah satu, kecuali kamu memang mengejar untung dari aturan Full Trade.",
                         "The gap between buying and selling prices usually loses you money. Pick one, unless you are deliberately profiting from a Full Trade rule."), OURS)
    advice = {t.good: t for t in trades(s, r)}
    for good in r.exports:
        tip, title = advice.get(good), tr(f"Ekspor {good}", f"Exporting {good}")
        if tip is None:
            yield Verdict("unknown", title, tr("Asisten belum punya dasar yang cukup untuk menilai ini di wilayahmu.",
                                               "The assistant doesn't have enough to judge this for your region."), OURS, trade=True)
        else:
            yield Verdict("ok" if tip.action == "export" else "fix", title, tip.why, tip.source, trade=True)
    for good in r.imports:
        tip, title = advice.get(good), tr(f"Impor {good}", f"Importing {good}")
        if tip and tip.action == "import":
            yield Verdict("ok", title, tip.why, tip.source, trade=True)
        elif tip and tip.action == "export":
            yield Verdict("fix", title, tr("Wilayahmu bisa menghasilkannya sendiri, sedangkan barang impor dikenai tarif tambahan.",
                                           "Your region can make this itself, while imported goods carry an extra tariff."), MONEY, trade=True)
        else:
            yield Verdict("unknown", title, tr("Wajar jika stoknya memang kurang, tetapi asisten belum bisa melihat stok tiap barang.",
                                               "Reasonable if you are short of it, but the assistant can't see the stock of each good yet."), OURS, trade=True)


def trades(s: dict, r: Region) -> list[Trade]:
    out: list[Trade] = []

    def add(good, action, source, indonesian, english):
        out.append(Trade(good, action, tr(indonesian, english), source))

    if rich(r, "iron"):
        add("Iron Slab", "export", IRON,
            "Besimu melimpah. 1 Iron Ore menjadi 1 Iron Slab di Bloomery, jadi bandingkan harga jual keduanya di Trading Post.",
            "Your iron is rich. 1 Iron Ore becomes 1 Iron Slab in the Bloomery, so compare both selling prices at the Trading Post.")
        add("Tools", "export", IRON, "Lanjutan dari Iron Slab: 1 slab menjadi 1 Tools di Smithy. Sisakan untuk dipakai sendiri.",
            "The next step after Iron Slab: 1 slab becomes 1 Tools in the Smithy. Keep some for yourself.")
        add("Iron Ore", "export", MONEY, "Boleh dijual mentah di awal, sambil menunggu Bloomery selesai.",
            "Fine to sell raw early on, while you wait for the Bloomery.")
    elif has(r, "iron"):
        add("Iron Ore", "hold", IRON, "Besimu tidak melimpah, jadi bisa habis. Simpan untuk Tools dan senjata sendiri.",
            "Your iron isn't a rich deposit, so it can run out. Keep it for your own Tools and weapons.")
        add("Iron Slab", "hold", IRON, "Besimu bisa habis. Simpan untuk kebutuhan sendiri dulu.",
            "Your iron can run out. Keep it for your own needs first.")
    elif r.resources.iron == "none":
        add("Tools", "import", OURS, "Wilayahmu tidak punya besi. Beli secukupnya jika ada bangunan yang memerlukan Tools.",
            "Your region has no iron. Buy just enough when a building needs Tools.")

    if rich(r, "clay"):
        add("Rooftiles", "export", ATLAS, "Tanah liatmu melimpah. 1 Clay menjadi 1 Rooftiles di Clay Furnace.",
            "Your clay is rich. 1 Clay becomes 1 Rooftiles in the Clay Furnace.")
        add("Clay", "export", MONEY, "Boleh dijual mentah sebelum Clay Furnace selesai.",
            "Fine to sell raw until the Clay Furnace is ready.")
    elif has(r, "clay"):
        add("Clay", "hold", OLD, "Tanah liatmu bisa habis, dan genteng dipakai untuk menaikkan level rumah.",
            "Your clay can run out, and rooftiles are used to upgrade houses.")
    elif r.resources.clay == "none":
        add("Rooftiles", "import", OLD, "Wilayahmu tidak punya tanah liat, sedangkan genteng nanti dipakai untuk menaikkan level rumah.",
            "Your region has no clay, and rooftiles are needed later to upgrade houses.")

    if rich(r, "stone"):
        add("Rubble Stone", "export", ATLAS, "Batumu melimpah. Sisakan untuk gereja dan Granary.",
            "Your stone is rich. Keep some for the church and the Granary.")
    elif has(r, "stone"):
        add("Rubble Stone", "hold", ATLAS, "Batumu tidak melimpah, jadi bisa habis. Gereja dan Granary memerlukannya.",
            "Your stone isn't a rich deposit, so it can run out. The church and the Granary need it.")

    if rich(r, "berries"):
        if s.get("supplies_months", 0) >= 6:
            add("Dye", "export", OLD, "Berimu melimpah dan persediaan makanan aman. 1 Berries menjadi 1 Dye di Dyer's Workshop.",
                "Your berries are rich and food is secure. 1 Berries becomes 1 Dye in the Dyer's Workshop.")
            add("Berries", "export", OLD, "Jual kelebihannya saja, karena ini juga makanan.",
                "Only sell the surplus, since this is food too.")
        else:
            add("Dye", "hold", OLD, "Nanti bagus untuk ekspor, tetapi sekarang berinya lebih dibutuhkan untuk makanan.",
                "A good export later, but right now you need the berries as food.")
            add("Berries", "hold", OURS, "Ini makanan utamamu. Pertimbangkan untuk menjualnya jika persediaan sudah 6 bulan atau lebih.",
                "This is your main food. Consider selling once supplies reach 6 months or more.")
    if has(r, "animals"):
        add("Leather", "export", ATLAS,
            "Hunting Camp juga menghasilkan Hides. 1 Hides menjadi 1 Leather di Tannery. Sisakan untuk kebutuhan pakaian warga.",
            "The Hunting Camp also yields Hides. 1 Hides becomes 1 Leather in the Tannery. Keep some for your villagers' clothing.")
        add("Hides", "export", MONEY, "Boleh langsung dijual jika belum punya Tannery.",
            "Fine to sell directly if you have no Tannery yet.")
    if s.get("living_space", 0) < 0:
        add("Timber", "hold", SCREEN, "Masih dibutuhkan untuk rumah.", "Still needed for homes.")
        add("Planks", "hold", SCREEN, "Masih dibutuhkan untuk bangunan.", "Still needed for buildings.")
    if month_of(s) in (9, 10, 11, 12, 1, 2) or s.get("fuel", 99) < 40:
        add("Firewood", "hold", SCREEN, "Stok kayu bakar belum aman untuk dijual.", "Your firewood stock isn't safe to sell yet.")
    if r.fertility == "poor":
        add("Barley", "import", OURS, "Tanahmu kurang subur. Barley nanti dibutuhkan untuk membuat Ale.",
            "Your soil is poor. Barley is needed later to make Ale.")
    return out


def plan(s: dict, r: Region) -> list[Step]:
    """The suggested order. done only when the building is on record."""
    built = lambda *names: all(n in r.built for n in names)
    steps = [
        Step(tr("Rumah untuk semua keluarga", "Homes for every family"),
             tr("Keluarga yang terlalu lama tanpa rumah menurunkan approval.",
                "Families left without a home for too long lower approval."), GUIDE, s.get("living_space", -1) >= 0),
        Step(tr("Kayu dan kayu bakar", "Timber and firewood"),
             tr("Logging Camp dan Woodcutter's Lodge, masing-masing 1 keluarga.",
                "A Logging Camp and a Woodcutter's Lodge, 1 family each."), ATLAS, built("Logging Camp", "Woodcutter's Lodge")),
    ]
    sources = sorted((kb for kb in FOOD if has(r, kb[0])), key=lambda kb: not rich(r, kb[0]))[:2]
    if sources:
        much = tr(" melimpah", ", rich")
        names = tr(" lalu ", " then ").join(f"{b} ({resource_name(k)}{much if rich(r, k) else ''})" for k, b in sources)
        steps.append(Step(tr("Makanan dari wilayah sendiri", "Food from your own region"),
                          tr(f"{names}. Dua jenis makanan juga membantu rumah naik level.",
                             f"{names}. Two kinds of food also help houses level up."), SCREEN, built(*(b for _, b in sources))))
    steps.append(Step("Well, Marketplace, Granary, Storehouse, Church",
                      tr("Ini syarat dan penunjang rumah level 2, dan rumah level 2 ke atas menghasilkan kekayaan wilayah.",
                         "These are required for or support level 2 houses, and houses at level 2 and above produce regional wealth."),
                      ATLAS, built("Well", "Marketplace", "Granary", "Storehouse", "Church")))
    mineral = next((k for k in MINED if rich(r, k)), None)
    if not mineral and region_has_unnamed_mine(r):
        steps.append(Step(tr("Pastikan jenis tambang bermahkotamu", "Identify your crowned mine"),
                          tr("Arahkan kursor ke ikon beliung di peta, lalu isi di Wilayahku. Ini calon modal dagang utamamu, jadi jangan ditebak.",
                             "Hover over the pickaxe icon on the map, then fill it in under My region. It may become your main trade good, so don't guess."), SCREEN))
    if mineral:
        name = resource_name(mineral)
        steps.append(Step(tr(f"Mining Pit di {name}", f"Mining Pit on {name}"),
                          tr(f"Biayanya 4 Planks menurut data 0.8.100, jadi bangun Sawpit dulu. {name.capitalize()} ini modal dagang utamamu.",
                             f"It costs 4 Planks according to 0.8.100 data, so build a Sawpit first. This {name} is your main trade good."),
                          ATLAS, built("Mining Pit")))
        if mineral == "iron":
            steps.append(Step(tr("Bloomery, lalu Smithy", "Bloomery, then Smithy"),
                              tr("Ore menjadi slab, slab menjadi Tools. Bloomery memerlukan kayu bakar, jadi stoknya harus lancar.",
                                 "Ore becomes slabs, slabs become Tools. The Bloomery burns firewood, so keep the supply steady."),
                              IRON, built("Bloomery", "Smithy")))
    steps.append(Step(tr("Trading Post di King's Road", "Trading Post on the King's Road"),
                      tr("4 Timber dan minimal 1 keluarga. Harga tiap barang sudah terlihat sebelum kamu membeli rute dagang.",
                         "4 Timber and at least 1 family. You can see the price of each good before buying a trade route."),
                      MONEY, built("Trading Post")))
    if mineral:
        steps.append(Step(tr("Poin development: Charcoal Burning, lalu Deep Mining", "Development points: Charcoal Burning, then Deep Mining"),
                          tr("Deposit bermahkota bisa dijadikan tambang dalam yang tidak pernah habis, dengan biaya sekitar 10 Planks dan 50 kekayaan wilayah. Di versi 0.8.117 hasilnya dikurangi.",
                             "A crowned deposit can become a deep mine that never runs out, for about 10 Planks and 50 regional wealth. Its output was reduced in 0.8.117."), IRON))
    return steps


def unknowns(s: dict, r: Region) -> list[str]:
    out = []
    if not s:
        out.append(tr("Angka desamu, karena bar atas belum terbaca.",
                      "Your village numbers, because the top bar hasn't been read yet."))
    missing = ", ".join(resource_name(k) for k in type(r.resources).model_fields if getattr(r.resources, k) == "unknown")
    if missing:
        out.append(tr(f"Ada atau tidaknya {missing} di wilayahmu.", f"Whether your region has {missing}."))
    if "pickaxe" in r.pending:
        out.append(tr("Jenis tambang dari ikon beliung. Arahkan kursor ke ikonnya, lalu isi di Wilayahku.",
                      "What the pickaxe icon stands for. Hover over it, then fill it in under My region."))
    if r.fertility == "unknown":
        out.append(tr("Kesuburan tanah, jadi asisten belum bisa menyarankan ladang.",
                      "Soil fertility, so the assistant can't recommend fields yet."))
    if not bandits_near(r):
        out.append(tr("Ada atau tidaknya bandit. Sejauh ini belum terlihat di layar, tetapi bukan berarti pasti aman.",
                      "Whether there are bandits. None seen on screen so far, but that doesn't mean you are safe."))
    out.append(tr("Stok tiap barang, harga, dan letak bangunanmu. Periksa harga di Trading Post sebelum memutuskan.",
                  "The stock of each good, prices, and where your buildings are. Check prices at the Trading Post before deciding."))
    return out


TRADE_RULES = [
    (("Mulailah dari barang bermahkota yang melimpah di wilayahmu.", "Start with the crowned, rich goods of your region."), OURS),
    (("Jual 2 sampai 3 jenis barang secara bergantian. Jika satu barang dijual terus, harganya bisa turun.",
      "Rotate 2 to 3 kinds of goods. Selling the same one constantly can lower its price."), PATCH),
    (("Barang besar memerlukan rute dagang yang dibayar dengan kekayaan wilayah, dan rute berikutnya makin mahal.",
      "Large goods need a trade route paid with regional wealth, and each further route costs more."), PATCH),
    (("Barang impor dikenai tarif tambahan, jadi belilah yang benar-benar tidak bisa kamu buat.",
      "Imports carry an extra tariff, so only buy what you truly can't make."), MONEY),
]


def report(state: dict, region: Region) -> dict:
    rows = lambda items: [{**asdict(i), "source": tr(*i.source)} for i in items]
    return {
        "blockers": trade_blockers(state, region),
        "review": rows(review(state, region)),
        "plan": rows(plan(state, region)),
        "trades": rows(trades(state, region)),
        "rules": [{"text": tr(*text), "source": tr(*source)} for text, source in TRADE_RULES],
        "unknowns": unknowns(state, region),
    }


def as_text(state: dict, region: Region) -> str:
    """Material for the AI, so its answers rest on the same judgement."""
    label = {"ok": tr("benar", "right"), "better": tr("bisa lebih tepat", "could be better"),
             "fix": tr("perlu diperbaiki", "needs fixing"), "unknown": tr("belum bisa dinilai", "can't be judged yet")}
    action = {"export": tr("ekspor", "export"), "import": tr("impor", "import"),
              "hold": tr("jangan dijual dulu", "don't sell yet")}
    trade, step, done = tr("dagang", "trade"), tr("langkah", "step"), tr(" selesai", " done")
    rule, unknown, source = tr("aturan dagang", "trade rule"), tr("BELUM DIKETAHUI", "UNKNOWN"), tr("sumber", "source")
    lines = [f"- [{label[v.status]}] {v.title}: {v.why} ({source}: {tr(*v.source)})" for v in review(state, region)]
    lines += [f"- [{trade}: {action[t.action]}] {t.good}: {t.why} ({source}: {tr(*t.source)})" for t in trades(state, region)]
    lines += [f"- [{step}{done if p.done else ''}] {p.title}: {p.why} ({source}: {tr(*p.source)})" for p in plan(state, region)]
    lines += [f"- [{rule}] {tr(*text)} ({source}: {tr(*src)})" for text, src in TRADE_RULES]
    lines += [f"- [{unknown}] {text}" for text in unknowns(state, region)]
    return "\n".join(lines)
