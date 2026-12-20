const $ = (selector) => document.querySelector(selector);

// --- Language ---
// The Indonesian sentence is the key, its translation is in en.js.
const LANG = localStorage.getItem("language") === "en" ? "en" : "id";
const LOCALE = LANG === "en" ? "en-GB" : "id-ID";
function tr(text, values = {}) {
  const found = LANG === "en" ? EN[text] ?? text : text;
  return found.replace(/\{(\w+)\}/g, (_, name) => values[name]);
}
function translatePage() {
  document.documentElement.lang = LANG;
  document.title = tr(document.title);
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const text = walker.currentNode.data.trim();
    if (text) walker.currentNode.data = walker.currentNode.data.replace(text, () => tr(text));
  }
  for (const name of ["aria-label", "title", "placeholder"]) {
    for (const node of document.querySelectorAll(`[${name}]`)) node.setAttribute(name, tr(node.getAttribute(name)));
  }
}
translatePage();

const pages = ["saran", "wilayah", "strategi", "tanya", "model", "pengaturan"];
const SUGGESTIONS = [
  tr("Apakah yang sudah saya lakukan ini benar?"),
  tr("Barang apa yang cocok saya ekspor dan impor?"),
  tr("Apa yang perlu disiapkan sebelum musim dingin?"),
];
const OUTDATED = tr("Asisten yang sedang berjalan masih versi lama. Tutup jendela hitamnya, lalu buka lagi start.bat.");
let current = null; // last status from the server
let shownTip = null;
let tips = [];
let filter = "all";
let selectedTip = null;
let models = [];
let settingsLoaded = false;

async function api(path, method = "GET", body) {
  let res;
  try {
    res = await fetch("/api/" + path, {
      method,
      headers: { "X-Assistant": "1", ...(body && { "Content-Type": "application/json" }) },
      body: body && JSON.stringify(body),
    });
  } catch {
    throw new Error(tr("Asisten tidak berjalan. Buka lagi start.bat."));
  }
  const data = await res.json().catch(() => ({}));
  // The page is new but the program has not been restarted yet.
  if (["Not Found", "Method Not Allowed"].includes(data.detail)) throw new Error(OUTDATED);
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : tr("Permintaan gagal. Periksa lagi isiannya."));
  return data;
}

// All text goes in through textContent, so an AI answer cannot inject HTML.
function el(tag, text = "", className = "", ...children) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  node.append(...children);
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

function button(text, onClick, className = "", iconName = "") {
  const node = iconName ? el("button", "", className, icon(iconName), el("span", text)) : el("button", text, className);
  node.type = "button";
  node.addEventListener("click", onClick);
  return node;
}

const heading = (text, iconName, tag = "h2") => el(tag, "", "with-mark", icon(iconName), el("span", text));

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text; // don't trigger screen readers when nothing changed
}

// Run an action with its button locked, and show errors next to it.
async function run(btn, errorNode, action, busyText) {
  const label = btn.querySelector("span") || btn;
  const original = label.textContent;
  errorNode.textContent = "";
  btn.disabled = true;
  if (busyText) label.textContent = busyText;
  try {
    await action();
  } catch (e) {
    errorNode.textContent = e.message;
  } finally {
    btn.disabled = false;
    if (busyText) label.textContent = original;
  }
}

function ask(text, yes = tr("Hapus")) {
  const dialog = $("#confirm");
  $("#confirm-text").textContent = text;
  $("#confirm-yes").textContent = yes;
  dialog.returnValue = "no";
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "yes"), { once: true });
  });
}
for (const btn of document.querySelectorAll("[data-close]")) {
  btn.addEventListener("click", () => btn.closest("dialog").close());
}

function showNotice(text, link = null) {
  $("#notice").hidden = !text;
  setText($("#notice span"), text);
  $("#notice a").hidden = !link;
  if (link) {
    $("#notice a").href = link[0];
    setText($("#notice a"), link[1]);
  }
}

const timeOf = (iso) => new Date(iso).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });

function dayOf(iso) {
  const date = new Date(iso);
  const yesterday = new Date();
  yesterday.setDate(yesterday.getDate() - 1);
  if (date.toDateString() === new Date().toDateString()) return tr("Hari ini");
  if (date.toDateString() === yesterday.toDateString()) return tr("Kemarin");
  return date.toLocaleDateString(LOCALE, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
}

function dayInline(iso) { // for use inside a sentence
  const day = dayOf(iso);
  return [tr("Hari ini"), tr("Kemarin")].includes(day) ? day.toLowerCase() : day;
}

// --- Status ---
async function refresh() {
  try {
    current = await api("status");
  } catch (e) {
    setText($("#state"), tr("Asisten tidak berjalan"));
    $("#state").dataset.kind = "off";
    showNotice(e.message);
    return;
  }
  const s = current.settings;
  // The language was changed in another tab. Don't reload while there is unsaved input.
  if (s.language && s.language !== LANG && !regionDirty && !$("#question").value) return useLanguage(s.language);
  const [text, kind] = s.paused ? [tr("Saran dijeda"), "off"]
    : current.busy ? [tr("Menyiapkan saran"), "busy"]
    : current.game_active ? [tr("Game aktif"), "on"] : [tr("Menunggu game"), ""];
  setText($("#state"), text);
  $("#state").dataset.kind = kind;
  setText($("#side-trigger"), s.trigger === "hotkey" ? tr("Tombol {key}", { key: s.hotkey }) : tr("Setiap {n} detik", { n: s.interval_seconds }));
  setText($("#side-model"), current.active ? current.active.model : tr("Belum dipilih"));
  setText($("#pause span"), s.paused ? tr("Lanjutkan saran") : tr("Jeda saran"));
  $("#pause use").setAttribute("href", s.paused ? "#i-play" : "#i-pause");

  const setup = !current.active ? tr("Belum ada model AI. Saran tetap berjalan dari angka di layar, tetapi halaman Tanya belum bisa dipakai.")
    : !current.ai_ready ? tr("Model {model} belum terbukti berfungsi, jadi AI belum dipakai.", { model: current.active.model }) : "";
  const page = "#" + pageName();
  if (current.notice) showNotice(current.notice);
  else if (current.new_game && !page.startsWith("#wilayah")) {
    showNotice(tr("Tampaknya kamu memulai permainan baru, jadi catatannya dipisahkan dari yang lama."), ["#wilayah", tr("Lihat atau batalkan")]);
  }
  else if (!current.region_known && !page.startsWith("#wilayah")) {
    showNotice(tr("Asisten belum mengenal wilayahmu. Buka Manor Lords sebentar, atau isi sendiri."), ["#wilayah", tr("Isi sekarang")]);
  } else if (current.to_confirm && !page.startsWith("#wilayah")) {
    showNotice(tr("Hal di wilayahmu yang perlu dipastikan agar sarannya tepat: {n}.", { n: current.to_confirm }), ["#wilayah", tr("Jawab sekarang")]);
  } else showNotice(setup, page !== "#model" && ["#model", tr("Pilih model")]);
  setText($("#side-region"), current.region || tr("Belum terbaca"));
  setText($("#ask-region"), current.region || tr("yang sedang dimainkan"));
  if (page === "#wilayah") loadRegions();
  if (page === "#strategi") loadStrategy();

  const canShoot = current.vision && current.screenshot_age !== null;
  $("#with-shot").disabled = !canShoot;
  if (!canShoot) $("#with-shot").checked = false;
  setText($("#shot-label"), canShoot
    ? tr("Sertakan layar game, {n} menit lalu", { n: Math.max(1, Math.round(current.screenshot_age / 60)) })
    : tr("Sertakan layar game (belum tersedia)"));
  setText($("#limit-help"), tr("Terpakai hari ini: {n}. Isi 0 untuk mematikan AI.", { n: current.ai_calls_today }));

  if (!settingsLoaded) fillSettings(s);
  if (current.latest_tip !== shownTip) {
    const latest = current.latest_tip;
    await loadTips();
    shownTip = latest;
  }
}

$("#pause").addEventListener("click", async () => {
  if (!current) return;
  try {
    await api("settings", "PUT", { ...current.settings, paused: !current.settings.paused });
  } catch { /* refresh shows the problem */ }
  refresh();
});

function useLanguage(language) {
  localStorage.setItem("language", language);
  location.reload();
}
for (const btn of document.querySelectorAll("[data-lang]")) {
  btn.setAttribute("aria-pressed", btn.dataset.lang === LANG);
  btn.addEventListener("click", async () => {
    const language = btn.dataset.lang;
    if (language === LANG) return;
    try {
      const { settings } = await api("status");
      if (!settings.language) throw new Error(OUTDATED);
      await api("settings", "PUT", { ...settings, language });
      useLanguage(language);
    } catch (e) {
      showNotice(e.message);
    }
  });
}

// --- Navigation ---
// #wilayah/tambah (add) and #wilayah/ubah/<name> (edit) open the form page.
const hashParts = () => location.hash.slice(1).split("/");
function pageName() {
  const [page, action] = hashParts();
  if (page === "wilayah" && action) return "wilayah-form";
  return pages.includes(page) ? page : "saran";
}

let shownHash = "";
async function navigate() {
  if (regionDirty && location.hash !== shownHash) {
    if ($("#confirm").open) return;
    if (!await ask(tr("Perubahan wilayahmu belum disimpan. Buang perubahannya?"), tr("Buang"))) {
      history.replaceState(null, "", shownHash);
      return;
    }
  }
  regionDirty = false;
  shownHash = location.hash;
  const page = pageName();
  for (const section of document.querySelectorAll("main > section")) section.hidden = section.id !== "page-" + page;
  for (const p of pages) {
    const link = $(`nav a[href="#${p}"]`);
    if (p === page.split("-")[0]) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  window.scrollTo(0, 0);
  $("#flash").textContent = page === "wilayah" ? flash : "";
  flash = "";
  if (page === "wilayah-form") openRegionForm();
  if (page === "model" && !models.length) loadModels();
  if (page === "tanya") loadQuestions().catch(() => {});
  refresh();
}
window.addEventListener("hashchange", navigate);
window.addEventListener("beforeunload", (event) => { if (regionDirty) event.preventDefault(); });

for (const btn of document.querySelectorAll("[data-clear]")) {
  btn.addEventListener("click", async () => {
    const isTip = btn.dataset.clear === "tip";
    const text = isTip ? tr("Hapus semua riwayat saran, termasuk gambar layar dan penilaianmu?") : tr("Hapus semua riwayat pertanyaan?");
    if (!await ask(text)) return;
    try {
      await api("history/" + btn.dataset.clear, "DELETE");
      await (isTip ? loadTips() : loadQuestions());
    } catch (e) {
      showNotice(e.message);
    }
  });
}

// --- Advice history ---
const RATINGS = { good: tr("Membantu"), bad: tr("Keliru") };
const narrow = matchMedia("(max-width: 1080px)"); // on narrow screens the list and the detail take turns

async function loadTips() {
  tips = await api("history/tip");
  $("[data-clear=tip]").hidden = !tips.length;
  renderTips();
}

function tipRow(t) {
  const row = button("", () => {
    selectedTip = t.id;
    renderTips();
    if (narrow.matches) {
      $("#page-saran").classList.add("show-detail");
      window.scrollTo(0, 0);
      $("#detail").focus({ preventScroll: true });
    }
  }, "tip");
  if (t.id === selectedTip) row.setAttribute("aria-current", "true");
  let thumb = el("span", tr("Tanpa gambar"), "thumb none");
  if (t.shot) {
    thumb = el("img", "", "thumb");
    Object.assign(thumb, { loading: "lazy", alt: "", src: `/api/shots/${t.id}?small=true` });
  }
  const meta = el("span", timeOf(t.created_at), "meta");
  if (t.rating) meta.append(el("span", RATINGS[t.rating], "badge " + t.rating));
  row.dataset.id = t.id;
  row.append(thumb, el("span", "", "", el("strong", t.title), meta));
  return row;
}

function renderTips() {
  const focused = document.activeElement?.closest?.(".tip")?.dataset.id;
  for (const btn of document.querySelectorAll("[data-filter]")) {
    const key = btn.dataset.filter;
    setText(btn.querySelector("span"), String(key === "all" ? tips.length : tips.filter((t) => t.rating === key).length));
    btn.setAttribute("aria-pressed", key === filter);
  }
  // Advice that was just rated stays visible even when it no longer matches the filter.
  const rows = tips.filter((t) => filter === "all" || t.rating === filter || t.id === selectedTip);
  if (!rows.some((t) => t.id === selectedTip)) selectedTip = rows[0]?.id ?? null;

  const nodes = [];
  let day = "";
  for (const t of rows) {
    if (dayOf(t.created_at) !== day) {
      day = dayOf(t.created_at);
      nodes.push(el("h2", day, "day"));
    }
    nodes.push(tipRow(t));
  }
  if (!rows.length) {
    nodes.push(el("div", "", "card empty",
      el("h2", tips.length ? tr("Tidak ada saran di sini") : tr("Belum ada saran")),
      el("p", tips.length ? tr("Coba pilih saringan lain.")
        : tr("Buka Manor Lords, lalu tekan tombol saran. Saran dan gambar layarnya akan tercatat di sini."))));
  }
  $("#page-saran .review").classList.toggle("no-tips", !rows.length);
  if (!rows.length) $("#page-saran").classList.remove("show-detail");
  $("#tips").replaceChildren(...nodes);
  if (focused) $(`.tip[data-id="${focused}"]`)?.focus({ preventScroll: true });
  renderDetail(tips.find((t) => t.id === selectedTip));
}

function renderDetail(t) {
  const box = $("#detail");
  if (!t) {
    box.replaceChildren();
    delete box.dataset.id;
    return;
  }
  if (box.dataset.id === String(t.id)) return; // don't lose a comment that is being written
  box.dataset.id = t.id;

  const problem = el("p", "", "error");
  problem.setAttribute("role", "alert");
  const remove = button(tr("Hapus"), async () => {
    if (!await ask(tr('Hapus saran "{title}" beserta gambarnya?', { title: t.title }))) return;
    run(remove, problem, async () => {
      await api("history/tip/" + t.id, "DELETE");
      // Move to the neighbouring advice, so deleting several in a row is easy.
      const at = tips.findIndex((other) => other.id === t.id);
      selectedTip = (tips[at + 1] || tips[at - 1])?.id ?? null;
      $("#page-saran").classList.remove("show-detail");
      await loadTips();
    });
  }, "quiet-danger", "trash");
  const back = button(tr("Kembali ke daftar"), () => {
    $("#page-saran").classList.remove("show-detail");
    $(`.tip[data-id="${t.id}"]`)?.focus();
  }, "back", "back");
  const note = el("article", "", "parchment", el("h2", t.title),
    el("div", "", "", el("p", t.body), el("p", t.source, "source")));

  let picture = el("p", tr("Tidak ada gambar layar untuk saran ini."), "no-shot");
  if (t.shot) {
    const img = el("img");
    Object.assign(img, { src: `/api/shots/${t.id}`, alt: tr("Layar game saat saran ini dibuat. Klik untuk membuka ukuran penuh.") });
    picture = el("a", "", "shot", img);
    Object.assign(picture, { href: `/api/shots/${t.id}`, target: "_blank" });
  }

  const when = el("p", [dayOf(t.created_at), timeOf(t.created_at), t.region, t.game].filter(Boolean).join(", "), "when");
  const seen = el("section", "", "reading", heading(tr("Yang terbaca saat itu"), "eye", "h3"));
  if (t.reading.length) {
    if (t.shot) {
      const bar = el("div", "", "bar-zoom"); // top bar of the screen, enlarged
      bar.style.backgroundImage = `url(/api/shots/${t.id})`;
      seen.append(bar);
    }
    seen.append(el("p", tr("Cocokkan dengan gambarnya. Jika ada angka yang berbeda, tulis di catatan."), "help"),
      el("dl", "", "", ...t.reading.map((r) => el("div", "", "", el("dt", r.label), el("dd", String(r.value))))));
  } else seen.append(el("p", tr("Tidak ada angka yang tercatat."), "help"));

  box.replaceChildren(back, el("div", "", "detail-head", when, remove), problem, picture, note, ratingForm(t), seen);
}

function ratingForm(t) {
  const form = el("form", "", "rating");
  const error = el("p", "", "error");
  error.setAttribute("role", "alert");
  const status = el("span");
  status.setAttribute("role", "status");
  const comment = el("textarea");
  Object.assign(comment, { id: "comment", rows: 2, maxLength: 500, value: t.comment, placeholder: tr("Misalnya: rumah saya sebenarnya sudah cukup") });
  const label = el("label", tr("Catatan (boleh kosong)"), "field-label");
  label.htmlFor = "comment";

  const save = async (rating) => {
    const saved = await api(`history/tip/${t.id}/rating`, "PUT", { rating, comment: comment.value });
    const tip = tips.find((other) => other.id === t.id);
    if (tip) Object.assign(tip, saved);
    Object.assign(t, saved);
    paint();
    renderTips();
    status.textContent = tr("Tersimpan");
  };
  const choices = Object.entries(RATINGS).map(([key, text]) => {
    const btn = button(text, () => run(btn, error, () => save(t.rating === key ? "" : key)), "rate " + key, key === "good" ? "up" : "down");
    btn.dataset.key = key;
    return btn;
  });
  const paint = () => choices.forEach((btn) => btn.setAttribute("aria-pressed", btn.dataset.key === t.rating));
  paint();

  const submit = el("button", tr("Simpan catatan"));
  submit.type = "submit";
  form.append(el("h3", tr("Bagaimana sarannya?")), el("div", "", "rate-row", ...choices), label, comment,
    el("div", "", "actions", submit, status), error);
  comment.addEventListener("input", () => { status.textContent = tr("Belum disimpan"); });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    run(submit, error, () => save(t.rating));
  });
  return form;
}

for (const btn of document.querySelectorAll("[data-filter]")) {
  btn.addEventListener("click", () => {
    filter = btn.dataset.filter;
    selectedTip = null;
    renderTips();
  });
}

// --- Regions ---
const RESOURCES = { berries: tr("Beri"), animals: tr("Hewan buruan"), fish: tr("Ikan"), stone: tr("Batu"), iron: tr("Besi"), clay: tr("Tanah liat"), salt: tr("Garam") };
const FERTILITY = { unknown: tr("Belum diketahui"), good: tr("Subur"), medium: tr("Sedang"), poor: tr("Kurang subur") };
const GOODS = ["Iron Ore", "Iron Slab", "Tools", "Clay", "Rooftiles", "Rubble Stone", "Berries", "Dye", "Meat", "Hides", "Leather",
  "Shoes", "Timber", "Planks", "Firewood", "Charcoal", "Vegetables", "Eggs", "Barley", "Wheat", "Ale", "Weapons"];
const AMOUNTS = { unknown: tr("Belum diketahui"), none: tr("Tidak ada"), normal: tr("Ada"), rich: tr("Melimpah") };
const BUILDINGS = ["Logging Camp", "Woodcutter's Lodge", "Granary", "Storehouse", "Forager Hut", "Hunting Camp",
  "Fishing Hut", "Marketplace", "Well", "Church", "Hitching Post", "Sawpit", "Trading Post", "Farmhouse", "Tavern",
  "Mining Pit", "Bloomery", "Smithy", "Stonecutter Camp", "Clay Furnace", "Tannery", "Dyer's Workshop", "Charcoal Kiln"];
const AMOUNT_COLOR = { rich: "good", normal: "warn", good: "good", medium: "warn", poor: "bad" };
let regionDirty = false;
let flash = ""; // message shown after changing page

function choiceRow(name, label, options) {
  const group = el("div", "", "options");
  for (const [value, text] of Object.entries(options)) {
    const input = el("input");
    Object.assign(input, { type: "radio", name, value });
    group.append(el("label", "", "", input, el("span", text)));
  }
  const row = el("div", "", "row", el("span", "", "row-label", icon(name.replace("res-", "")), el("span", label)), group);
  group.setAttribute("role", "radiogroup");
  group.setAttribute("aria-label", label);
  return row;
}

$("#resources").append(
  ...Object.entries(RESOURCES).map(([key, label]) => choiceRow("res-" + key, label, AMOUNTS)),
  choiceRow("fertility", tr("Kesuburan tanah"), FERTILITY));
const checkbox = (group, name, text) => {
  const input = el("input");
  Object.assign(input, { type: "checkbox", name: group, value: name });
  return el("label", "", "", input, el("span", text));
};
$("#built").append(...BUILDINGS.map((name) => checkbox("built", name, name)));
$("#goods").append(...GOODS.map((name) => {
  const row = el("div", "", "trade-row", el("span", name), checkbox("exports", name, tr("Ekspor")), checkbox("imports", name, tr("Impor")));
  row.setAttribute("role", "group");
  row.setAttribute("aria-label", name);
  return row;
}));
const checked = (group) => [...document.querySelectorAll(`[name=${group}]:checked`)].map((box) => box.value);

const pick = (name, value) => { document.querySelector(`input[name="${name}"][value="${value}"]`).checked = true; };
const picked = (name) => document.querySelector(`input[name="${name}"]:checked`).value;

const ICON_ANSWERS = { fish: tr("Ikan"), salt: tr("Garam"), clay: tr("Tanah liat"), iron: tr("Besi"), bandits: tr("Kamp bandit"), ignore: tr("Bukan semuanya") };
let shownRegions = "";
let base = null; // the region when the form was opened, so later notes by the assistant are not overwritten
let editing = ""; // name of the region being edited, empty when adding

async function loadRegions() {
  let data, icons, gameList;
  try {
    [data, icons, gameList] = await Promise.all([api("regions"), api("icons"), api("games")]);
  } catch (e) {
    shownRegions = "";
    $("#regions").replaceChildren(el("div", "", "card empty", el("h2", tr("Catatan wilayah belum bisa dibuka")), el("p", e.message)));
    return;
  }
  showGames(gameList);
  const key = JSON.stringify([data, icons]);
  if (key === shownRegions) return;
  shownRegions = key;
  const focused = document.activeElement?.dataset?.focus;
  const active = data.regions.find((r) => r.name === data.active);
  if (active) renderPending(active.name, active, icons);
  else $("#pending").replaceChildren();
  // The one being played comes first.
  $("#regions").replaceChildren(...(data.regions.length
    ? data.regions.sort((a, b) => (b === active) - (a === active)).map((r) => regionCard(r, r === active))
    : [el("div", "", "card empty", el("h2", tr("Belum ada wilayah")),
      el("p", tr("Buka Manor Lords sebentar selagi asisten menyala, maka wilayahmu akan tercatat sendiri. Kamu juga bisa menambahkannya lewat tombol di atas.")))]));
  if (focused) document.querySelector(`[data-focus="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
}

function regionCard(r, active) {
  const error = el("p", "", "error");
  error.setAttribute("role", "alert");
  const edit = el("a", "", "btn", icon("edit"), el("span", tr("Ubah")));
  edit.href = "#wilayah/ubah/" + encodeURIComponent(r.name);
  edit.setAttribute("aria-label", tr("Ubah {name}", { name: r.name }));
  edit.dataset.focus = "ubah-" + r.name;
  const remove = button(tr("Hapus"), async () => {
    if (!await ask(tr("Hapus {name}? Catatan, riwayat saran, dan gambarnya ikut terhapus. Jika wilayah ini masih kamu mainkan, asisten akan mulai mencatatnya lagi dari awal.", { name: r.name }))) return;
    run(remove, error, async () => {
      await api("region/" + encodeURIComponent(r.name), "DELETE");
      await loadTips();
      await refresh();
    });
  }, "quiet-danger", "trash");
  remove.setAttribute("aria-label", tr("Hapus {name}", { name: r.name }));
  remove.dataset.focus = "hapus-" + r.name;

  const tile = (key, label, value, text) => el("li", "", value === "unknown" ? "unknown" : "", icon(key),
    el("span", label), el("span", text, "badge " + (AMOUNT_COLOR[value] || "")));
  const names = (list) => list.length ? list.join(", ") : tr("Belum ada yang tercatat");
  const facts = el("dl", "", "facts",
    el("div", "", "", el("dt", tr("Sudah dibangun")), el("dd", names(r.built))),
    ...(r.building.length ? [el("div", "", "", el("dt", tr("Sedang dibangun")), el("dd", r.building.join(", ")))] : []),
    el("div", "", "", el("dt", tr("Diekspor")), el("dd", names(r.exports))),
    el("div", "", "", el("dt", tr("Diimpor")), el("dd", names(r.imports))),
    ...(r.note ? [el("div", "", "", el("dt", tr("Catatan")), el("dd", r.note))] : []));
  const readings = r.reading.length ? [
    el("div", "", "sub-head", heading(tr("Angka terakhir"), "eye", "h3"),
      el("span", r.state_at ? `${dayOf(r.state_at)}, ${timeOf(r.state_at)}` : "", "help")),
    el("dl", "", "numbers", ...r.reading.map((x) => el("div", "", "", el("dt", x.label), el("dd", String(x.value))))),
  ] : [];

  return el("article", "", "card region",
    el("header", "", "", el("h2", r.name), ...(active ? [el("span", tr("Dipakai untuk saran"), "badge active-mark")] : []),
      el("div", "", "tools", edit, remove)),
    error,
    el("div", "", "region-body",
      heading(tr("Sumber daya"), "berries", "h3"),
      el("ul", "", "tiles", ...Object.entries(RESOURCES).map(([key, label]) => tile(key, label, r.resources[key], AMOUNTS[r.resources[key]])),
        tile("fertility", tr("Tanah"), r.fertility, FERTILITY[r.fertility])),
      heading(tr("Bangunan dan perdagangan"), "house", "h3"), facts, ...readings));
}

// --- Region form ---
function showPart(part) {
  for (const btn of document.querySelectorAll("[data-part]")) btn.setAttribute("aria-pressed", btn.dataset.part === part);
  for (const panel of document.querySelectorAll("[data-panel]")) panel.hidden = panel.dataset.panel !== part;
}
for (const btn of document.querySelectorAll("[data-part]")) btn.addEventListener("click", () => showPart(btn.dataset.part));

async function openRegionForm() {
  const form = $("#region");
  const submit = form.querySelector("[type=submit]");
  const [, action, name] = hashParts();
  editing = "";
  form.reset();
  showPart("resources");
  form.querySelector(".error").textContent = "";
  $("#region-saved").textContent = "";
  submit.disabled = true; // don't allow saving before the content has loaded
  try {
    const wanted = action === "ubah" && name ? decodeURIComponent(name) : "";
    setText($("#region-title"), wanted ? tr("Ubah {name}", { name: wanted }) : tr("Tambah wilayah"));
    const found = wanted && (await api("regions")).regions.find((r) => r.name === wanted);
    if (wanted && !found) throw new Error(tr("{name} tidak ada di permainan ini. Kembali ke Wilayahku, lalu pilih lagi.", { name: wanted }));
    base = found || await api("region/" + encodeURIComponent("-")); // empty form
    editing = wanted;
  } catch (e) {
    form.querySelector(".error").textContent = e.message;
    return;
  }
  $("#region-name").value = editing;
  for (const key of Object.keys(RESOURCES)) {
    const label = document.querySelector(`[name="res-${key}"]`).closest(".row").querySelector(".row-label > span");
    label.replaceChildren(RESOURCES[key], ...(base.auto.includes(key) ? [el("small", tr("Terbaca dari layar"))] : []));
    pick("res-" + key, base.resources[key]);
  }
  pick("fertility", base.fertility);
  for (const group of ["built", "exports", "imports"]) {
    for (const box of document.querySelectorAll(`[name=${group}]`)) box.checked = base[group].includes(box.value);
  }
  $("#region-note").value = base.note;
  submit.disabled = false;
}

// --- Games ---
function showGames(data) {
  const list = $("#game");
  const key = JSON.stringify(data);
  if (list.dataset.key === key) return;
  list.dataset.key = key;
  list.replaceChildren(...data.games.map((g) => {
    const option = el("option", g.name + (g.regions.length ? `: ${g.regions.join(", ")}` : ": " + tr("masih kosong")));
    option.value = g.id;
    option.dataset.name = g.name;
    return option;
  }));
  list.value = data.active;
}

async function changeGame(btn, path, method, body) {
  await run(btn, $("#game-error"), async () => {
    showGames(await api(path, method, body));
    $("#flash").textContent = "";
    await loadTips(); // its history may have been deleted too
    await refresh();
  });
}
const chosenGame = () => $("#game").selectedOptions[0];
$("#game").addEventListener("change", (event) => changeGame(event.target, "games/" + event.target.value, "PUT"));
$("#new-game").addEventListener("click", (event) => changeGame(event.currentTarget, "games", "POST"));
$("#delete-game").addEventListener("click", async (event) => {
  const btn = event.currentTarget;
  const game = chosenGame();
  if (game && await ask(tr("Hapus {name}? Catatan wilayah, riwayat saran, gambar layar, dan pertanyaan dari permainan ini ikut terhapus dan tidak bisa dikembalikan.", { name: game.textContent }))) {
    changeGame(btn, "games/" + game.value, "DELETE");
  }
});
$("#rename-game").addEventListener("click", () => {
  if (!chosenGame()) return;
  $("#game-form .error").textContent = "";
  $("#game-name").value = chosenGame().dataset.name;
  $("#game-dialog").showModal();
  $("#game-name").select();
});
$("#game-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  run(form.querySelector("[type=submit]"), form.querySelector(".error"), async () => {
    showGames(await api(`games/${chosenGame().value}/name`, "PUT", { name: $("#game-name").value.trim() }));
    $("#game-dialog").close();
  });
});

// Things seen on screen but not certain. Better to ask than to guess.
function renderPending(name, region, icons) {
  const error = el("p", "", "error");
  error.setAttribute("role", "alert");
  const answer = (text, resource, amount) => {
    const btn = button(text, () => run(btn, error, async () => {
      await api(`region/${encodeURIComponent(name)}/confirm`, "POST", { name: resource, amount });
      await refresh();
    }));
    return btn;
  };
  const rows = Object.entries(region.pending).map(([key, amount]) => {
    const size = amount === "rich" ? " " + tr("bermahkota (melimpah)") : "";
    const [text, buttons] = key === "pickaxe"
      ? [tr("Ada ikon beliung{size} di peta. Panduan lama menyebutnya besi, tetapi asisten belum yakin. Arahkan kursor ke ikonnya, lalu pilih nama yang muncul.", { size }),
        ["iron", "clay", "salt"].map((r) => answer(RESOURCES[r], r, amount))]
      : [tr("Kamu mencatat {name} tidak ada, tetapi ikonnya{size} terlihat di peta. Apakah ada di wilayahmu?", { name: RESOURCES[key].toLowerCase(), size }),
        [answer(tr("Ya, ada"), key, amount), answer(tr("Tidak"), key, "none")]];
    return el("div", "", "ask-row", el("p", text), el("div", "", "rate-row", ...buttons));
  });
  for (const icon of icons) {
    const img = el("img", "", "icon-shot");
    Object.assign(img, { src: `/api/icons/${icon.id}`, alt: tr("Ikon dari peta") });
    const choose = Object.entries(ICON_ANSWERS).map(([value, text]) => {
      const btn = button(text, () => run(btn, error, async () => {
        await api(`icons/${icon.id}`, "POST", { name: value });
        await refresh();
      }));
      return btn;
    });
    rows.push(el("div", "", "ask-row with-icon", img, el("div", "", "",
      el("p", tr("Ikon ini terlihat di peta, tetapi asisten belum mengenalnya. Ikon apa ini? Cukup dijawab sekali, selanjutnya asisten akan ingat.")),
      el("div", "", "rate-row", ...choose))));
  }
  if (region.bandits_at && Date.now() - new Date(region.bandits_at) < 3600000) {
    const gone = button(tr("Sudah beres"), () => run(gone, error, async () => {
      await api(`region/${encodeURIComponent(name)}/no-bandits`, "POST");
      await refresh();
    }));
    rows.push(el("div", "", "ask-row", el("p", tr("Bandit terlihat di sekitar sini. Apakah masih ada?")), el("div", "", "rate-row", gone)));
  }
  $("#pending").replaceChildren(...(rows.length ? [el("div", "", "card pending", heading(tr("Perlu kamu pastikan"), "question"), ...rows, error)] : []));
}

$("#region").addEventListener("input", () => {
  regionDirty = true;
  $("#region-saved").textContent = tr("Belum disimpan");
});
$("#region").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  run(form.querySelector("[type=submit]"), form.querySelector(".error"), async () => {
    const name = $("#region-name").value.trim();
    await api("region/" + encodeURIComponent(editing || name), "PUT", {
      resources: Object.fromEntries(Object.keys(RESOURCES).map((key) => [key, picked("res-" + key)])),
      base_resources: base.resources,
      fertility: picked("fertility"),
      built: checked("built"), base_built: base.built, exports: checked("exports"), imports: checked("imports"),
      note: $("#region-note").value.trim(),
      new: !editing, rename: editing ? name : "",
    });
    regionDirty = false;
    flash = tr("Catatan {name} tersimpan. Saran berikutnya sudah memakai catatan ini.", { name });
    location.hash = "#wilayah";
  });
});

// --- Strategy ---
const STATUS = { ok: [tr("Benar"), "good"], better: [tr("Bisa lebih baik"), "warn"], fix: [tr("Perlu diperbaiki"), "bad"], unknown: [tr("Belum bisa dinilai"), ""] };
let shownStrategy = "";
let strategyRegion = ""; // empty means follow the region being played
let strategyGame = 0; // 0 means follow the game in use
$("#strategy-game").addEventListener("change", (event) => {
  strategyGame = Number(event.target.value);
  strategyRegion = "";
  loadStrategy();
});
$("#strategy-use").addEventListener("click", (event) => run(event.currentTarget, $("#strategy-error"), async () => {
  await api("games/" + $("#strategy-game").value, "PUT");
  strategyGame = 0;
  await refresh();
}));
const fillSelect = (select, options, value) => {
  select.replaceChildren(...options.map(([key, text]) => Object.assign(el("option", text), { value: key })));
  select.value = value;
};
$("#strategy-region").addEventListener("change", (event) => {
  strategyRegion = event.target.value;
  loadStrategy();
});
const section = (title, iconName, about) => [heading(title, iconName), el("p", about, "help about")];

async function loadStrategy() {
  let data;
  try {
    data = await api(`strategy?game=${strategyGame}&region=${encodeURIComponent(strategyRegion)}`);
  } catch { return; } // refresh already shows the problem
  const key = JSON.stringify(data);
  if (key === shownStrategy) return;
  shownStrategy = key;
  if (!data.games) {
    $("#strategy").replaceChildren(el("div", "", "card empty wide", el("h2", tr("Strategi belum bisa dibuka")), el("p", OUTDATED)));
    return;
  }
  $("#strategy-pick").hidden = data.regions.length < 2;
  fillSelect($("#strategy-region"), data.regions.map((name) => [name, name === data.active_region ? tr("{name} (terakhir dimainkan)", { name }) : name]), data.region);
  $("#strategy-game-pick").hidden = data.games.length < 2;
  fillSelect($("#strategy-game"), data.games.map((g) => [g.id, g.id === data.active_game ? tr("{name} (sedang dipakai)", { name: g.name }) : g.name]), data.game_id);
  $("#strategy-other").hidden = data.game_id === data.active_game;
  setText($("#strategy-other span"), tr("Kamu hanya melihat. Saran di game masih memakai permainan lain."));
  if (!data.ready) {
    setText($("#strategy-about"), tr("Belum ada catatan untuk {game}.", { game: data.game }));
    $("#strategy").replaceChildren(el("div", "", "card empty wide", el("h2", tr("Belum ada wilayah yang dikenal")),
      el("p", tr("Jalankan Manor Lords sebentar selagi asisten menyala. Isi wilayahmu akan tercatat sendiri."))));
    return;
  }
  setText($("#strategy-about"), [tr("Khusus untuk {region} di {game}.", data),
    ...(data.state_at ? [tr("Berdasarkan layar {when}.", { when: `${dayInline(data.state_at)} ${timeOf(data.state_at)}` })] : []),
    tr("Yang belum diketahui tidak akan ditebak.")].join(" "));
  const source = (text) => el("small", tr("Sumber: {text}", { text }));
  const badge = ([text, color]) => el("span", text, "badge " + color);
  const waiting = data.blockers.length > 0;
  const ACTIONS = { export: [waiting ? tr("Ekspor nanti") : tr("Ekspor"), waiting ? "" : "good"], import: [waiting ? tr("Impor nanti") : tr("Impor"), waiting ? "" : "good"], hold: [tr("Jangan dijual dahulu"), "warn"] };

  const trade = el("table", "", "trade", el("thead", "", "", el("tr", "", "", el("th", tr("Barang")), el("th", tr("Saran")), el("th", tr("Alasan")))),
    el("tbody", "", "", ...data.trades.map((t) => el("tr", "", "", el("td", t.good, "good-name"), el("td", "", "", badge(ACTIONS[t.action])), el("td", t.why, "", source(t.source))))));
  const list = (items) => el("ul", "", "plain", ...items);

  $("#strategy").replaceChildren(el("div", "", "",
    ...section(tr("Penilaian desamu sekarang"), "check", tr("Apa yang sudah benar dan apa yang perlu dibereskan. Merah paling penting.")),
    el("div", "", "card verdicts", ...data.review.map((v) => el("div", "", "verdict", badge(STATUS[v.status]),
      el("div", "", "", el("h3", v.title), el("p", v.why), source(v.source))))),
    ...section(tr("Langkah berikutnya"), "list", tr("Kerjakan mulai dari nomor paling atas. Yang sudah selesai diberi tanda.")),
    el("ol", "", "card steps", ...data.plan.map((p) => el("li", "", p.done ? "done" : "",
      el("h3", p.title, "", ...(p.done ? [badge([tr("Selesai"), "good"])] : [])), el("p", p.why), source(p.source))))), el("div", "", "",
    ...section(tr("Ekspor dan impor"), "trade", tr("Barang yang cocok dijual atau dibeli, dilihat dari sumber daya wilayah ini.")),
    ...(waiting ? [el("p", tr("Belum waktunya berdagang. Bereskan dahulu: {list}.", { list: data.blockers.join(", ") }), "notice")] : []),
    el("div", "", "card table-wrap", trade),
    list(data.rules.map((r) => el("li", r.text + " ", "", source(r.source)))),
    ...section(tr("Yang belum diketahui"), "question", tr("Jika ini dilengkapi, penilaian di atas menjadi lebih tepat.")),
    list(data.unknowns.map((text) => el("li", text))),
    el("p", "", "", Object.assign(el("a", tr("Lengkapi isi wilayah")), { href: "#wilayah/ubah/" + encodeURIComponent(data.region) }))));
}

// --- Ask ---
async function loadQuestions(scroll = true) {
  const rows = (await api("history/question")).reverse();
  $("[data-clear=question]").hidden = !rows.length;
  const nodes = rows.flatMap((q) => [
    el("div", q.question, "bubble me"),
    el("div", q.body, "bubble ai"),
    questionFoot(q),
  ]);
  if (!rows.length) {
    nodes.push(el("div", "", "empty",
      el("h2", tr("Ingin bertanya apa?")),
      el("p", tr("Pilih contoh atau tulis pertanyaanmu sendiri."))));
  }
  $("#questions").replaceChildren(...nodes);
  if (rows.length && scroll) window.scrollTo(0, document.body.scrollHeight);
}

$("#suggestions").append(...SUGGESTIONS.map((text) => button(text, () => {
  $("#question").value = text;
  $("#question").focus();
})));

function questionFoot(q) {
  const again = button(tr("Ubah dan tanya lagi"), () => {
    $("#question").value = q.question;
    $("#question").focus();
  }, "link", "edit");
  const remove = button(tr("Hapus"), async () => {
    if (!await ask(tr("Hapus pertanyaan ini beserta jawabannya?"))) return;
    run(remove, $("#ask .error"), async () => {
      await api("history/question/" + q.id, "DELETE");
      await loadQuestions(false);
    });
  }, "link quiet-danger", "trash");
  return el("div", "", "stamp", el("span", `${dayOf(q.created_at)} ${timeOf(q.created_at)}, ${q.source}`), again, remove);
}

$("#ask").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  const question = $("#question").value.trim();
  if (!question) return;
  run(form.querySelector("button"), form.querySelector(".error"), async () => {
    await api("ask", "POST", { question, with_screenshot: $("#with-shot").checked });
    $("#question").value = "";
    await loadQuestions();
  }, tr("Menunggu jawaban"));
});

$("#question").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  if (!$("#ask button").disabled) $("#ask").requestSubmit();
});

// --- Models ---
async function loadModels() {
  await run($("#reload-models"), $("#model-error"), async () => {
    const data = await api("models");
    models = data.models;
    renderModels();
    $("#providers").replaceChildren(...data.providers.map(providerCard),
      button(tr("Tambah provider"), () => openProvider(), "add-provider", "plus"));
  }, tr("Memuat"));
}

function providerCard(p) {
  const count = models.filter((m) => m.provider === p.name).length;
  const card = el("div", "", "card provider",
    el("strong", p.name, "", el("span", p.error ? tr("Bermasalah") : tr("{n} model", { n: count }), "badge " + (p.error ? "bad" : "good"))),
    el("span", p.base_url, "url"));
  if (p.error) {
    const fault = el("span", p.error, "fault");
    fault.title = p.error;
    card.append(fault);
  }
  card.append(el("div", "", "", button(tr("Ubah"), () => openProvider(p), "", "edit"), button(tr("Hapus"), async () => {
    if (!await ask(tr("Hapus provider {name} beserta API key-nya?", { name: p.name }))) return;
    try {
      await api("providers/" + encodeURIComponent(p.name), "DELETE");
      await loadModels();
      refresh();
    } catch (e) {
      $("#model-error").textContent = e.message;
    }
  }, "quiet-danger", "trash")));
  return card;
}

const RESULTS = { LOLOS: [tr("Lolos"), "good"], SEBAGIAN: [tr("Sebagian"), "warn"], TEKS: [tr("Teks saja"), "warn"], ERROR: [tr("Error"), "bad"] };

function modelRow(m) {
  const split = m.result.indexOf(": ");
  const [label, color] = RESULTS[m.result.slice(0, split)] || [tr("Belum diuji"), ""];
  const result = el("td", "", "result", el("span", label, "badge " + color));
  if (m.result) result.append(el("small", m.result.slice(split + 2)));
  result.title = m.result;

  const choice = { provider: m.provider, model: m.model };
  const use = button(m.active ? tr("Dipakai") : tr("Pakai"), () => run(use, $("#model-error"), async () => {
    // Test first, so a failing model isn't chosen silently.
    if (!m.result || m.result.startsWith("ERROR")) m.result = (await api("models/test", "POST", choice)).result;
    if (m.result.startsWith("ERROR")) {
      renderModels();
      throw new Error(tr("{model} tidak bisa dipakai sekarang. Pilih model lain.", { model: m.model }) + " " + m.result.slice(7));
    }
    await api("models/use", "POST", choice);
    models.forEach((other) => { other.active = other === m; });
    renderModels();
    refresh();
  }, tr("Memeriksa")));
  use.disabled = m.active;
  const test = button(tr("Uji"), () => run(test, $("#model-error"), async () => {
    m.result = (await api("models/test", "POST", choice)).result;
    renderModels();
    refresh();
  }, tr("Menguji")));
  return el("tr", "", m.active ? "active" : "",
    el("td", m.model, "model-name", el("small", m.provider)), result, el("td", "", "", test, use));
}

function renderModels() {
  const filter = $("#filter").value.toLowerCase();
  const rows = models.filter((m) => `${m.provider} ${m.model}`.toLowerCase().includes(filter))
    .sort((a, b) => b.active - a.active).map(modelRow);
  if (!rows.length) {
    const cell = el("td", models.length ? tr("Tidak ada model yang cocok.") : tr("Belum ada model. Periksa provider di atas."));
    cell.colSpan = 3;
    cell.style.textAlign = "left";
    rows.push(el("tr", "", "", cell));
  }
  $("#models").replaceChildren(...rows);
}
$("#reload-models").addEventListener("click", loadModels);
$("#filter").addEventListener("input", renderModels);

function openProvider(p) {
  $("#add-provider").reset();
  $("#add-provider .error").textContent = "";
  $("#provider-title").textContent = p ? tr("Ubah {name}", { name: p.name }) : tr("Tambah provider");
  $("#p-name").value = p?.name ?? "";
  $("#p-name").readOnly = Boolean(p);
  $("#p-url").value = p?.base_url ?? "";
  $("#p-key-help").textContent = p ? tr("Kosongkan jika API key-nya tidak berubah.") : tr("Hanya disimpan di PC ini.");
  $("#provider-dialog").showModal();
  $(p ? "#p-key" : "#p-name").focus();
}

$("#add-provider").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  run(form.querySelector("[type=submit]"), form.querySelector(".error"), async () => {
    await api("providers", "POST", {
      name: $("#p-name").value.trim(), base_url: $("#p-url").value.trim(), api_key: $("#p-key").value,
      edit: $("#p-name").readOnly,
    });
    form.reset(); // don't leave the key on the page
    $("#provider-dialog").close();
    loadModels();
  });
});

// --- Settings ---
function fillSettings(s) {
  settingsLoaded = true;
  $(`input[name=trigger][value=${s.trigger}]`).checked = true;
  $("#hotkey").value = s.hotkey;
  $("#interval").value = s.interval_seconds;
  $("#overlay").value = s.overlay_seconds;
  $("#limit").value = s.daily_limit;
  syncTrigger();
}

function syncTrigger() {
  const trigger = $("input[name=trigger]:checked").value;
  for (const row of document.querySelectorAll("[data-for]")) row.hidden = row.dataset.for !== trigger;
  // An invalid hidden field can block the Save button without any message.
  $("#interval").disabled = trigger !== "interval";
}
$("#settings").addEventListener("input", () => { syncTrigger(); $("#saved").textContent = tr("Belum disimpan"); });

$("#settings").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  const trigger = $("input[name=trigger]:checked").value;
  run(form.querySelector("[type=submit]"), form.querySelector(".error"), async () => {
    if (!current) throw new Error(tr("Asisten tidak berjalan. Buka lagi start.bat."));
    await api("settings", "PUT", {
      ...current.settings,
      trigger,
      hotkey: $("#hotkey").value,
      interval_seconds: trigger === "interval" ? Number($("#interval").value) : current.settings.interval_seconds,
      overlay_seconds: Number($("#overlay").value),
      daily_limit: Number($("#limit").value),
    });
    $("#saved").textContent = tr("Tersimpan");
    await refresh();
  });
});

$("#preview").addEventListener("click", (event) =>
  run(event.currentTarget, $("#settings .error"), () => api("preview", "POST")));

navigate();
setInterval(refresh, 3000);
