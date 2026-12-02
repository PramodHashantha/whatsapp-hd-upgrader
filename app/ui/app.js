/* HD Upgrader UI. Talks to Python through window.pywebview.api (see app/api.py). */
const $ = (id) => document.getElementById(id);
let api = null;

const state = {
  folder: null,         // {path, photos, videos}
  phone: { state: "none" },
  results: null,        // {upgrade:[], already:[], none:[]}
  selected: new Set(),
  tab: "upgrade",
  polling: null,
  source: { kind: "phone" },  // or {kind:"folder", path, photos, videos}
  mirrorFolder: "",
};

const STAGES = {
  phone: ["Reading your folder", "Listing phone", "Checking photo sizes on the phone", "Copying likely HD copies", "Matching pictures"],
  folder: ["Reading your folder", "Listing the other folder", "Checking photo sizes", "Matching pictures"],
};
const scanStages = () => STAGES[state.source.kind];
const fromPhone = () => state.source.kind === "phone";

/* ---------- formatting ---------- */
function fmtBytes(n) {
  if (n == null) return "";
  if (n >= 1e9) return (n / 1e9).toFixed(1) + " GB";
  if (n >= 1e6) return (n / 1e6).toFixed(1) + " MB";
  return Math.max(1, Math.round(n / 1e3)) + " KB";
}
function fmtDims(d) { return d ? `${d[0]}×${d[1]}` : ""; }
function fmtEta(s) {
  if (s == null || !isFinite(s)) return "";
  if (s < 10) return "Almost done";
  if (s < 60) return "Less than a minute left";
  if (s >= 5400) return `About ${(s / 3600).toFixed(1)} hours left`;
  const m = Math.round(s / 60);
  return m === 1 ? "About 1 minute left" : `About ${m} minutes left`;
}
function plural(n, one, many) { return `${Number(n).toLocaleString()} ${n === 1 ? one : many}`; }
function baseName(p) { return p.split(/[\\/]/).filter(Boolean).pop(); }
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

/* ---------- screens & steps ---------- */
const STEP_OF = { choose: "choose", scanning: "scan", review: "review", upgrading: "upgrade", done: "upgrade" };
const ORDER = ["choose", "scan", "review", "upgrade"];
let currentScreen = "choose";
function show(screen) {
  currentScreen = screen;
  document.querySelectorAll(".screen").forEach((s) => (s.hidden = s.id !== "screen-" + screen));
  $("openMirror").classList.toggle("current", screen === "mirror");
  // the copy tool is only reachable from the start screen or itself (not mid-scan/upgrade)
  $("openMirror").disabled = !["choose", "review", "done", "mirror"].includes(screen);
  const cur = screen in STEP_OF ? ORDER.indexOf(STEP_OF[screen]) : -1;
  document.querySelectorAll(".steps li").forEach((li) => {
    const i = ORDER.indexOf(li.dataset.step);
    li.classList.toggle("current", i === cur && screen !== "done");
    li.classList.toggle("done", i < cur || (screen === "done" && i === cur));
    li.toggleAttribute("aria-current", i === cur);
  });
}

/* ---------- confirm dialog ---------- */
function confirmBox(title, body, yes) {
  return new Promise((resolve) => {
    const d = $("confirm");
    $("cfTitle").textContent = title;
    $("cfBody").textContent = body;
    $("cfYes").textContent = yes;
    d.returnValue = "";
    d.onclose = () => resolve(d.returnValue === "yes");
    d.showModal();
  });
}

/* ---------- phone ---------- */
const PHONE_HELP = {
  none: {
    title: "Connect your phone",
    body: `<ol><li>Connect the phone to this PC with a USB cable.</li>
      <li>Turn on <strong>USB debugging</strong>: Settings → About phone → tap <strong>MIUI version</strong> 7 times,
      then Settings → Additional settings → Developer options → <strong>USB debugging</strong>.</li>
      <li>When the phone asks “Allow USB debugging?”, tap <strong>Allow</strong>.</li></ol>`,
  },
  unauthorized: {
    title: "Allow this PC on your phone",
    body: `<p>Unlock the phone and tap <strong>Allow</strong> on the “Allow USB debugging?” message.
      If you don’t see it, unplug the cable and plug it back in.</p>`,
  },
  several: { title: "Pick a phone", body: "" },
  no_adb: {
    title: "Phone tools missing",
    body: `<p>The Android phone tools (adb) were not found. Reinstall HD Upgrader, or install
      Android platform-tools and restart the app.</p>`,
  },
};

function renderPhone() {
  const p = state.phone;
  const pill = $("phonePill");
  pill.dataset.state = p.state;
  const labels = {
    ready: [p.model, "Connected"],
    none: ["No phone", "Connect with a USB cable"],
    unauthorized: ["Phone waiting", "Tap Allow on the phone"],
    several: ["Several phones", "Pick one to scan"],
    no_adb: ["Phone tools missing", "See the main screen"],
  }[p.state] || ["No phone", ""];
  $("phoneName").textContent = labels[0];
  $("phoneSub").textContent = labels[1];

  const help = $("phoneHelp");
  if (p.state === "ready" || (!fromPhone() && currentScreen === "choose")) {
    help.hidden = true;
  } else {
    const h = PHONE_HELP[p.state] || PHONE_HELP.none;
    $("phoneHelpTitle").textContent = h.title;
    if (p.state === "several") {
      $("phoneHelpBody").innerHTML = "";
      p.devices.filter((d) => d.state === "device").forEach((d) => {
        const b = document.createElement("button");
        b.className = "secondary";
        b.style.marginRight = "8px";
        b.textContent = d.model;
        b.onclick = async () => { state.phone = await api.select_device(d.serial); renderPhone(); };
        $("phoneHelpBody").appendChild(b);
      });
    } else {
      $("phoneHelpBody").innerHTML = h.body;
    }
    help.hidden = false;
  }
  renderScanButton();
}

function renderScanButton() {
  const n = state.folder ? plural(state.folder.photos + state.folder.videos, "file", "files") : "";
  if (fromPhone()) {
    $("scanBtn").textContent = "Scan phone";
    $("scanBtn").disabled = !(state.folder && state.phone.state === "ready");
    $("scanHint").textContent = !state.folder ? "Choose a folder to continue"
      : state.phone.state !== "ready" ? "Connect your phone to continue"
      : `Checks ${state.phone.model} for HD copies of ${n}`;
  } else {
    const src = state.source.path;
    $("scanBtn").textContent = "Find HD copies";
    $("scanBtn").disabled = !(state.folder && src);
    $("scanHint").textContent = !state.folder ? "Choose a folder to continue"
      : !src ? "Choose where to look"
      : `Checks “${baseName(src)}” for HD copies of ${n}`;
  }
}

/* ---------- where to look ---------- */
function renderSource() {
  document.querySelectorAll(".segmented [role=radio]").forEach((b) =>
    b.setAttribute("aria-checked", b.dataset.source === state.source.kind));
  const folderMode = !fromPhone();
  $("pickSource").hidden = !folderMode;
  const s = state.source;
  $("pickSource").classList.toggle("chosen", !!s.path);
  $("sourceName").textContent = s.path ? baseName(s.path) : "Choose where to look";
  $("sourceMeta").textContent = s.path
    ? `${s.path} · ${plural(s.photos, "photo", "photos")}${s.videos ? ", " + plural(s.videos, "video", "videos") : ""}`
    : "Sub-folders are included";
  $("sourceAction").textContent = s.path ? "Change" : "Browse";
  const offerMirror = folderMode && state.mirrorFolder && s.path !== state.mirrorFolder;
  $("useMirror").hidden = !offerMirror;
  $("chooseTitle").textContent = folderMode ? "Find HD copies on this PC" : "Find HD copies on your phone";
  $("chooseLead").textContent = folderMode
    ? "Pick a folder of WhatsApp photos, then the folder that may hold sharper copies, such as your phone copy. Matching photos are swapped in; the other folder is only read."
    : "Pick a folder of WhatsApp photos on this PC. HD Upgrader looks for sharper copies of the same pictures on your phone and swaps them in. Your phone is only read, never changed.";
  $("stepScanLabel").textContent = folderMode ? "Search folder" : "Scan phone";
  if (offerMirror) $("useMirror").textContent = `Use your phone copy (${baseName(state.mirrorFolder)})`;
  renderPhone();
}

async function setSource(kind, path) {
  const r = await api.set_source(kind, path || null);
  if (kind === "folder" && !r) { state.source = { kind: "folder" }; }
  else state.source = r && r.kind === "folder" ? r : { kind };
  state.results = null;
  renderSource();
}

async function refreshPhone() {
  try { state.phone = await api.phone_status(); } catch (e) { return; }
  renderPhone();
}

/* ---------- choose ---------- */
function renderFolder() {
  const f = state.folder;
  $("pickFolder").classList.toggle("chosen", !!f);
  $("folderName").textContent = f ? baseName(f.path) : "Choose a folder";
  $("folderMeta").textContent = f
    ? `${f.path} · ${plural(f.photos, "photo", "photos")}${f.videos ? ", " + plural(f.videos, "video", "videos") : ""}`
    : "Photos and videos in sub-folders are included";
  $("folderAction").textContent = f ? "Change" : "Browse";
  renderScanButton();
}

function chooseError(msg) {
  $("chooseError").textContent = msg || "";
  $("chooseError").hidden = !msg;
}

/* ---------- polling jobs ---------- */
function poll(onTick, onDone) {
  clearInterval(state.polling);
  state.polling = setInterval(async () => {
    const p = await api.progress();
    onTick(p);
    if (p.finished) { clearInterval(state.polling); state.polling = null; onDone(p); }
  }, 250);
}

function setMeter(el, p) {
  const frac = p.bytes_total ? p.bytes_done / p.bytes_total : p.total ? p.done / p.total : null;
  el.classList.toggle("indeterminate", frac == null);
  el.firstElementChild.style.width = frac == null ? "" : Math.min(100, frac * 100).toFixed(1) + "%";
  el.setAttribute("aria-valuenow", frac == null ? 0 : Math.round(frac * 100));
}

/* ---------- scan ---------- */
async function startScan() {
  chooseError("");
  const r = await api.start_scan();
  if (!r.ok) { chooseError(r.error); return; }
  $("scanCancel").disabled = false;
  $("scanTitle").textContent = fromPhone() ? "Scanning your phone" : `Searching “${baseName(state.source.path)}”`;
  $("scanLead").textContent = "Looking for sharper copies of the photos in your folder.";
  show("scanning");
  renderTasks({ stage: scanStages()[0], stages_done: [] });
  poll(tickScan, finishScan);
}

function renderTasks(p) {
  const ol = $("scanTasks");
  ol.innerHTML = "";
  scanStages().forEach((name) => {
    const li = document.createElement("li");
    const done = p.stages_done.includes(name) || (p.finished && !p.error);
    const active = !done && p.stage === name;
    li.className = done ? "done" : active ? "active" : "";
    let detail = "";
    if (active && p.total) {
      detail = p.bytes_total ? `${p.done} of ${p.total} · ${fmtBytes(p.bytes_done)} of ${fmtBytes(p.bytes_total)}`
                             : `${p.done} of ${p.total}`;
    }
    li.innerHTML = `<span class="mark"></span><span>${name}</span><span class="detail">${detail}</span>`;
    ol.appendChild(li);
  });
}

function tickScan(p) {
  renderTasks(p);
  setMeter($("scanMeter"), p);
  $("scanCount").textContent = p.total ? `${p.stage}: ${p.done} of ${p.total}` : p.stage || "";
  $("scanEta").textContent = fmtEta(p.eta_seconds);
  $("scanCurrent").textContent = p.message || "";
}

async function finishScan(p) {
  if (p.error) {
    show("choose");
    chooseError(p.error === "cancelled" ? "Scan cancelled. Files already copied are kept, so the next scan is faster." : p.error);
    return;
  }
  state.results = await api.results();
  state.selected = new Set(state.results.upgrade.map((r) => r.rel));
  state.tab = state.results.upgrade.length ? "upgrade" : "none";
  renderReview();
  show("review");
}

/* ---------- review ---------- */
function scaleGlyph(oldD, newD) {
  if (!oldD || !newD) return "";
  const box = 44;
  const k = box / Math.max(newD[0], newD[1]);
  const nw = newD[0] * k, nh = newD[1] * k;
  // old picture drawn at the same scale, rotated to the new orientation if needed
  let ow = oldD[0], oh = oldD[1];
  if ((ow > oh) !== (newD[0] > newD[1])) [ow, oh] = [oh, ow];
  ow *= k; oh *= k;
  const x0 = (48 - nw) / 2, y0 = (48 - nh) / 2;
  const factor = (newD[0] * newD[1]) / (oldD[0] * oldD[1]);
  return `<svg class="scale" viewBox="0 0 48 48" role="img" aria-label="${factor.toFixed(1)} times the pixels">
    <title>${factor.toFixed(1)}× the pixels</title>
    <rect class="new" x="${x0}" y="${y0}" width="${nw}" height="${nh}" rx="2"/>
    <rect class="old" x="${x0}" y="${y0 + nh - oh}" width="${ow}" height="${oh}" rx="1.5"/></svg>`;
}

function gainText(r) {
  if (r.old_dims && r.new_dims) {
    const f = (r.new_dims[0] * r.new_dims[1]) / (r.old_dims[0] * r.old_dims[1]);
    return `${f.toFixed(1)}× the pixels`;
  }
  return r.new_size && r.old_size ? `${(r.new_size / r.old_size).toFixed(1)}× larger file` : "";
}

let thumbObserver = null;
function observeThumbs() {
  if (thumbObserver) thumbObserver.disconnect();
  thumbObserver = new IntersectionObserver((entries) => {
    entries.forEach(async (e) => {
      if (!e.isIntersecting) return;
      const el = e.target;
      thumbObserver.unobserve(el);
      const url = await api.thumb(el.dataset.which, el.dataset.rel, 160);
      if (url) el.style.backgroundImage = `url("${url}")`;
    });
  }, { root: $("list"), rootMargin: "300px" });
  document.querySelectorAll(".thumb[data-rel]").forEach((t) => thumbObserver.observe(t));
}

function rowHtml(r, bucket) {
  const rel = esc(r.rel);
  const name = esc(baseName(r.rel));
  if (bucket === "upgrade") {
    const checked = state.selected.has(r.rel) ? "checked" : "";
    const dims = r.kind === "image"
      ? `<b>${fmtDims(r.old_dims)} → ${fmtDims(r.new_dims)}</b>`
      : `<b>Video</b>`;
    return `<div class="row" data-rel="${rel}">
      <input type="checkbox" ${checked} aria-label="Upgrade ${name}">
      <button class="thumb" data-which="local" data-rel="${rel}" aria-label="Compare ${name}"></button>
      <span class="arrow" aria-hidden="true">→</span>
      <button class="thumb after" data-which="hd" data-rel="${rel}" aria-label="Compare ${name}"></button>
      <span class="name"><strong>${name}</strong><small>${r.rel !== baseName(r.rel) ? rel : gainText(r)}</small></span>
      ${scaleGlyph(r.old_dims, r.new_dims) || "<span></span>"}
      <span class="nums">${dims}<span>${fmtBytes(r.old_size)} → ${fmtBytes(r.new_size)}</span></span>
    </div>`;
  }
  return `<div class="row no-check" data-rel="${rel}">
    <button class="thumb" data-which="local" data-rel="${rel}" aria-label="${name}" tabindex="-1"></button>
    <span class="name"><strong>${name}</strong><small>${esc(r.reason)}</small></span>
    <span class="nums"><b>${fmtDims(r.old_dims) || "Video"}</b><span>${fmtBytes(r.old_size)}</span></span>
  </div>`;
}

const EMPTY_FOLDER_UPGRADE = `<h2>No HD copies of these photos are in that folder</h2>
    <p>Try another folder, or scan the phone instead.</p>`;
const EMPTY = {
  upgrade: `<h2>No HD copies of these photos are on the phone</h2>
    <p>The phone only has the same standard-quality versions. To get them in HD:</p>
    <ul><li>Open the photo in WhatsApp on the phone and tap <strong>HD</strong> if it is offered, then scan again.</li>
    <li>Or ask the sender to resend them as <strong>documents</strong>, which keeps full quality.</li></ul>`,
  none: `<h2>Every photo has an HD copy</h2><p>Nothing is missing.</p>`,
  already: `<h2>No photos are HD yet</h2><p>Photos that are already high resolution show up here.</p>`,
};

function renderReview() {
  const res = state.results;
  const n = res.upgrade.length;
  $("countUpgrade").textContent = n;
  $("countNone").textContent = res.none.length;
  $("countAlready").textContent = res.already.length;
  $("reviewTitle").textContent = n ? `${plural(n, "photo", "photos")} can be upgraded` : "Nothing to upgrade";
  const phone = res.source !== "folder";
  const where = phone ? "on the phone" : "in that folder";
  $("tabNoneLabel").textContent = phone ? "No HD on phone" : "No HD found";
  const parts = [];
  if (res.none.length) parts.push(`${res.none.length} ${res.none.length === 1 ? "has" : "have"} no HD copy ${where}`);
  if (res.already.length) parts.push(`${res.already.length} ${res.already.length === 1 ? "is" : "are"} already HD`);
  $("reviewLead").textContent = (parts.length ? parts.join(", ") + ". " : "") + (phone
    ? `Checked ${res.phone_files.toLocaleString()} files on the phone and used ${res.candidates} possible matches.`
    : `Checked ${res.phone_files.toLocaleString()} files in “${baseName(res.source_path)}”.`);

  document.querySelectorAll('[role="tab"]').forEach((t) => t.setAttribute("aria-selected", t.dataset.tab === state.tab));
  $("selectTools").hidden = state.tab !== "upgrade" || !n;
  const rows = res[state.tab];
  $("list").innerHTML = rows.map((r) => rowHtml(r, state.tab)).join("");
  $("emptyState").innerHTML = state.tab === "upgrade" && !phone ? EMPTY_FOLDER_UPGRADE : EMPTY[state.tab];
  $("emptyState").hidden = rows.length > 0;
  $("list").hidden = rows.length === 0;
  observeThumbs();
  renderUpgradeButton();
}

function renderUpgradeButton() {
  const k = state.selected.size;
  $("upgradeBtn").textContent = k ? `Upgrade ${plural(k, "photo", "photos")}` : "Upgrade";
  $("upgradeBtn").disabled = k === 0;
  $("backupHint").textContent = k
    ? `Low-res originals move to “${baseName(state.folder.path)}_lowres_backup”, next to the folder.`
    : "Tick the photos you want to upgrade.";
}

async function openPreview(rel) {
  const r = state.results.upgrade.find((x) => x.rel === rel);
  if (!r) return;
  $("pvBefore").src = ""; $("pvAfter").src = "";
  $("pvName").textContent = baseName(rel);
  $("pvBeforeCap").textContent = `Now · ${fmtDims(r.old_dims)} · ${fmtBytes(r.old_size)}`;
  $("pvAfterCap").textContent = `HD ${state.results.source === "folder" ? "copy" : "from phone"} · ${fmtDims(r.new_dims)} · ${fmtBytes(r.new_size)}`;
  $("preview").showModal();
  const [a, b] = await Promise.all([api.thumb("local", rel, 900), api.thumb("hd", rel, 900)]);
  $("pvBefore").src = a; $("pvAfter").src = b;
}

/* ---------- upgrade ---------- */
async function startUpgrade() {
  const r = await api.start_upgrade([...state.selected]);
  if (!r.ok) { $("backupHint").textContent = r.error + " Click Scan again."; return; }
  $("upCancel").disabled = false;
  show("upgrading");
  poll((p) => {
    setMeter($("upMeter"), p);
    $("upCount").textContent = p.total ? `${p.done} of ${plural(p.total, "photo", "photos")}` : "";
    $("upEta").textContent = fmtEta(p.eta_seconds);
    $("upCurrent").textContent = p.message || "";
  }, finishUpgrade);
}

async function finishUpgrade() {
  const s = await api.done_summary();
  $("doneNum").textContent = s.upgraded;
  $("doneLabel").textContent = s.upgraded === 1 ? "photo upgraded" : "photos upgraded";
  const check = $("doneCheck");
  check.textContent = `${s.above} of ${s.total} photos in the folder are now above 1600 px.` +
    (s.cancelled ? " Stopped early at your request." : "");
  check.classList.toggle("good", s.total > 0 && s.above === s.total);
  $("doneErrors").hidden = !s.errors.length;
  $("doneErrors").textContent = s.errors.length
    ? `${plural(s.errors.length, "photo was", "photos were")} left unchanged: ` + s.errors.map((e) => `${baseName(e[0])} (${e[1]})`).join("; ")
    : "";
  $("doneFacts").innerHTML = `<dt>Folder</dt><dd>${esc(state.folder.path)}</dd>` +
    (s.backup_dir ? `<dt>Low-res originals</dt><dd>${esc(s.backup_dir)}</dd>` : "");
  const hasBackup = !!s.backup_dir;
  ["openBackup", "restoreBtn", "deleteBackupBtn"].forEach((id) => ($(id).hidden = !hasBackup));
  show("done");
}

/* ---------- copy phone to PC ---------- */
const SPACE_MARGIN = 200e6;
let mirrorStatus = null;

function renderMirrorFolder() {
  const f = state.mirrorFolder;
  $("pickMirror").classList.toggle("chosen", !!f);
  $("mirrorName").textContent = f ? baseName(f) : "Choose where to keep the copy";
  $("mirrorMeta").textContent = f ? f : "Pick a folder on a drive with enough free space";
  $("mirrorAction").textContent = f ? "Change" : "Browse";
  $("mirrorRailSub").textContent = f ? `Copy kept in “${baseName(f)}”` : "Keep a copy of all WhatsApp media";
}

function mirrorError(msg) {
  $("mirrorError").textContent = msg || "";
  $("mirrorError").hidden = !msg;
}

function selectedKinds() {
  return [["image", "mkImage"], ["video", "mkVideo"]].filter(([, id]) => $(id).checked).map(([k]) => k);
}

function renderMirrorStatus() {
  const st = mirrorStatus;
  if (!st || !st.ready) return;
  $("mirrorChecking").hidden = true;
  $("mirrorKinds").hidden = false;
  for (const [k, pre] of [["image", "mkImage"], ["video", "mkVideo"]]) {
    const b = st.by_kind[k];
    $(pre + "Total").textContent = `${b.total.toLocaleString()} · ${fmtBytes(b.total_bytes) || "0 KB"}`;
    $(pre + "Have").textContent = b.have.toLocaleString();
    $(pre + "New").textContent = b.todo ? `${b.todo.toLocaleString()} · ${fmtBytes(b.todo_bytes)}` : "None";
  }
  const kinds = selectedKinds();
  const todo = kinds.reduce((n, k) => n + st.by_kind[k].todo, 0);
  const bytes = kinds.reduce((n, k) => n + st.by_kind[k].todo_bytes, 0);
  const fits = bytes + SPACE_MARGIN <= st.free_bytes || todo === 0;
  $("mirrorSpace").className = "hint" + (fits ? "" : " bad");
  $("mirrorSpace").textContent = fits
    ? `${fmtBytes(st.free_bytes)} free on that drive.`
    : `Not enough space: ${fmtBytes(bytes)} to copy, only ${fmtBytes(st.free_bytes)} free. Pick a folder on another drive.`;
  $("mirrorStart").disabled = !todo || !fits;
  $("mirrorStart").textContent = todo ? `Copy ${todo.toLocaleString()} new ${todo === 1 ? "file" : "files"} (${fmtBytes(bytes)})`
                                      : "Everything is already copied";
}

async function checkMirror() {
  mirrorError("");
  mirrorStatus = null;
  $("mirrorRun").hidden = true;
  if (!state.mirrorFolder) { $("mirrorPanel").hidden = true; $("mirrorStart").disabled = true; return; }
  if (state.phone.state !== "ready") {
    $("mirrorPanel").hidden = true; $("mirrorStart").disabled = true;
    mirrorError("Connect your phone to see what’s new.");
    return;
  }
  $("mirrorPanel").hidden = false;
  $("mirrorChecking").hidden = false;
  $("mirrorKinds").hidden = true;
  $("mirrorSpace").textContent = "";
  $("mirrorStart").disabled = true;
  $("mirrorStart").textContent = "Copy new files";
  const r = await api.mirror_status_start();
  if (!r.ok) { mirrorError(r.error); $("mirrorPanel").hidden = true; return; }
  poll(() => {}, async (p) => {
    if (p.error) { mirrorError(p.error === "cancelled" ? "" : p.error); $("mirrorPanel").hidden = true; return; }
    mirrorStatus = await api.mirror_status();
    renderMirrorStatus();
  });
}

async function openMirror() {
  show("mirror");
  $("mirrorDone").hidden = true;
  $("mirrorOpen").hidden = !state.mirrorFolder;
  renderMirrorFolder();
  await checkMirror();
}

async function startMirror() {
  mirrorError("");
  const r = await api.start_mirror(selectedKinds());
  if (!r.ok) { mirrorError(r.error); return; }
  $("mirrorPanel").hidden = true;
  $("mirrorDone").hidden = true;
  $("mirrorRun").hidden = false;
  $("mirrorStart").hidden = true;
  $("mirrorBack").hidden = true;
  $("pickMirror").disabled = true;
  $("mirrorCancel").hidden = false;
  $("mirrorCancel").disabled = false;
  $("openMirror").disabled = true;
  poll((p) => {
    if (p.stage !== "Copying phone media") { $("mirrorCount").textContent = p.stage || ""; return; }
    setMeter($("mirrorMeter"), p);
    $("mirrorCount").textContent = `${p.done.toLocaleString()} of ${p.total.toLocaleString()} files · ${fmtBytes(p.bytes_done) || "0 KB"} of ${fmtBytes(p.bytes_total)}`;
    $("mirrorEta").textContent = fmtEta(p.eta_seconds);
    $("mirrorCurrent").textContent = p.message || "";
  }, finishMirror);
}

async function finishMirror(p) {
  $("mirrorRun").hidden = true;
  $("mirrorCancel").hidden = true;
  $("mirrorStart").hidden = false;
  $("mirrorBack").hidden = false;
  $("pickMirror").disabled = false;
  $("mirrorOpen").hidden = false;
  $("openMirror").disabled = false;
  const s = await api.mirror_summary();
  const done = $("mirrorDone");
  if (p.error && p.error !== "cancelled") {
    mirrorError(p.error);
    done.hidden = true;
  } else {
    done.hidden = false;
    done.classList.toggle("good", !s.cancelled && !s.failed);
    done.textContent = s.cancelled
      ? `Stopped. ${plural(s.copied, "file was", "files were")} copied (${fmtBytes(s.bytes) || "0 KB"}); the rest will be copied next time.`
      : `Copied ${plural(s.copied, "new file", "new files")} (${fmtBytes(s.bytes) || "0 KB"}).` +
        (s.skipped ? ` ${s.skipped.toLocaleString()} were already there.` : "") +
        (s.failed ? ` ${plural(s.failed, "file", "files")} could not be copied.` : "") +
        " Phone scans now use this copy, so they copy less.";
  }
  await checkMirror();
}

/* ---------- settings ---------- */
async function openSettings() {
  const s = await api.settings();
  $("setBefore").value = s.window_before;
  $("setAfter").value = s.window_after;
  $("cacheSize").textContent = "…";
  $("settings").showModal();
  $("cacheSize").textContent = fmtBytes(await api.cache_size()) || "0 KB";
}

/* ---------- wiring ---------- */
function wire() {
  $("pickFolder").onclick = async () => {
    const f = await api.choose_folder();
    if (f) { state.folder = f; chooseError(""); renderFolder(); }
  };
  $("scanBtn").onclick = startScan;
  $("scanCancel").onclick = () => { api.cancel(); $("scanCancel").disabled = true; $("scanLead").textContent = "Stopping…"; };
  $("rescanBtn").onclick = startScan;

  document.querySelectorAll('[role="tab"]').forEach((t) => (t.onclick = () => { state.tab = t.dataset.tab; renderReview(); }));
  $("selAll").onclick = () => { state.selected = new Set(state.results.upgrade.map((r) => r.rel)); renderReview(); };
  $("selNone").onclick = () => { state.selected.clear(); renderReview(); };
  $("list").addEventListener("change", (e) => {
    if (e.target.type !== "checkbox") return;
    const rel = e.target.closest(".row").dataset.rel;
    e.target.checked ? state.selected.add(rel) : state.selected.delete(rel);
    renderUpgradeButton();
  });
  $("list").addEventListener("click", (e) => {
    const t = e.target.closest(".row:not(.no-check) .thumb");
    if (t) openPreview(t.dataset.rel);
  });
  $("upgradeBtn").onclick = startUpgrade;
  $("upCancel").onclick = () => { api.cancel(); $("upCancel").disabled = true; };

  $("openFolder").onclick = () => api.open_path("folder");
  $("openBackup").onclick = () => api.open_path("backup");
  $("restoreBtn").onclick = async () => {
    if (!(await confirmBox("Restore originals?", "The low-res photos go back into the folder and replace the HD versions.", "Restore"))) return;
    const n = await api.restore_last();
    $("doneNum").textContent = 0;
    $("doneLabel").textContent = "photos upgraded";
    $("doneCheck").textContent = `${plural(n, "original was", "originals were")} put back. The folder is as it was before.`;
    $("doneCheck").classList.remove("good");
    $("doneFacts").innerHTML = `<dt>Folder</dt><dd>${esc(state.folder.path)}</dd>`;
    ["openBackup", "restoreBtn", "deleteBackupBtn"].forEach((id) => ($(id).hidden = true));
  };
  $("deleteBackupBtn").onclick = async () => {
    if (!(await confirmBox("Delete the backup?", "The low-res originals are deleted for good. The HD photos in your folder stay.", "Delete backup"))) return;
    await api.delete_last_backup();
    $("doneFacts").innerHTML = `<dt>Folder</dt><dd>${esc(state.folder.path)}</dd>`;
    ["openBackup", "restoreBtn", "deleteBackupBtn"].forEach((id) => ($(id).hidden = true));
  };
  $("againBtn").onclick = () => {
    state.folder = null; state.results = null;
    $("scanCancel").disabled = false; $("upCancel").disabled = false;
    renderFolder(); show("choose");
  };

  document.querySelectorAll(".segmented [role=radio]").forEach((b) => (b.onclick = async () => {
    const kind = b.dataset.source;
    if (kind === state.source.kind) return;
    chooseError("");
    if (kind === "folder" && state.mirrorFolder) await setSource("folder", state.mirrorFolder);
    else await setSource(kind);
  }));
  $("pickSource").onclick = async () => {
    const r = await api.choose_source_folder();
    if (r) { state.source = r; renderSource(); }
  };
  $("useMirror").onclick = () => setSource("folder", state.mirrorFolder);

  $("openMirror").onclick = openMirror;
  $("pickMirror").onclick = async () => {
    const f = await api.choose_mirror_folder();
    if (f) { state.mirrorFolder = f; renderMirrorFolder(); $("mirrorOpen").hidden = false; await checkMirror(); }
  };
  $("mkImage").onchange = renderMirrorStatus;
  $("mkVideo").onchange = renderMirrorStatus;
  $("mirrorStart").onclick = startMirror;
  $("mirrorCancel").onclick = () => { api.cancel(); $("mirrorCancel").disabled = true; };
  $("mirrorOpen").onclick = () => api.open_mirror_folder();
  $("mirrorBack").onclick = () => { clearInterval(state.polling); state.polling = null; show("choose"); renderSource(); };

  $("openSettings").onclick = openSettings;
  $("saveSettings").onclick = () => api.save_settings({ window_before: $("setBefore").value, window_after: $("setAfter").value });
  $("clearCache").onclick = async () => {
    await api.clear_cache();
    $("cacheSize").textContent = "0 KB";
  };
}

window.addEventListener("pywebviewready", async () => {
  api = window.pywebview.api;
  wire();
  show("choose");
  renderFolder();
  state.mirrorFolder = (await api.settings()).mirror_folder || "";
  renderMirrorFolder();
  renderSource();
  await refreshPhone();
  setInterval(async () => {
    if (state.polling) return;
    const was = state.phone.state;
    await refreshPhone();
    // phone plugged in while the copy screen is open: check what's new
    if (currentScreen === "mirror" && was !== "ready" && state.phone.state === "ready") checkMirror();
  }, 2500);
});
