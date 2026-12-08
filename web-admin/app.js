import { createClient } from "https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2/+esm";
import { initOpsPanels } from "./app-ops.js";

const CFG = window.CYNO_CLOUD_CONFIG || {};
const supabase = createClient(CFG.supabaseUrl, CFG.supabasePublishableKey);

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const STOPWORDS = new Set(["the", "a", "an", "of", "and", "to", "in", "on", "at", "for", "is", "are", "iit", "where", "how", "what"]);

let authMode = "signin";
let profile = null;       // { email, display_name, role, allowed_robots }
let robots = [];          // accessible robots
let activeRobotId = localStorage.getItem("cyno_active_robot") || CFG.defaultRobotId || "iit-main";
let kbEntries = [];
let configs = {};         // { assistant, games, wake, display }
let mediaItems = [];      // [{ kind, name, storage_path, sha256 }]
let telemetry = null;
let liveChan = null;
let dbChan = null;
let watchTimer = null;

// ---- Helpers & Role Checks ----
const canEditContent = () => profile && ["master", "client_admin", "editor"].includes(profile.role);
const canDeleteContent = () => profile && ["master", "client_admin"].includes(profile.role);
const canManageKeys = () => profile && ["master", "client_admin"].includes(profile.role);
const isMaster = () => profile && profile.role === "master";

function toast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove("show"), 3000);
}

function fmtDur(s) {
  if (s == null) return "—";
  if (s < 60) return `${Math.round(s)}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${Math.round(s % 60)}s`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

function mediaPublicUrl(storagePath) {
  return `${CFG.supabaseUrl}/storage/v1/object/public/cyno-media/${String(storagePath || "").replace(/^\/+/, "")}`;
}

async function sha256Hex(buffer) {
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function logAudit(action, entity, entityId, summary) {
  if (!profile || !activeRobotId) return;
  await supabase.from("audit_log").insert({
    robot_id: activeRobotId,
    actor_email: profile.email,
    actor_role: profile.role,
    action,
    entity,
    entity_id: String(entityId || ""),
    summary: String(summary || ""),
  });
}

function pokeRobot(event = "poke") {
  if (!liveChan) return;
  liveChan.send({ type: "broadcast", event, payload: { ts: Date.now() } }).catch(() => {});
}

// ---- Theme ----
function applyTheme(t) {
  localStorage.setItem("cyno_web_theme", t);
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
  [...$("themeSeg").children].forEach((b) => b.classList.toggle("on", b.dataset.t === t));
}
$("themeSeg").addEventListener("click", (e) => {
  const t = e.target.dataset.t;
  if (t) applyTheme(t);
});
applyTheme(localStorage.getItem("cyno_web_theme") || "auto");

// ---- Auth Flow ----
$("authModeSeg").addEventListener("click", (e) => {
  const m = e.target.dataset.mode;
  if (!m) return;
  authMode = m;
  [...$("authModeSeg").children].forEach((b) => b.classList.toggle("on", b.dataset.mode === m));
  $("btnAuthSubmit").textContent = m === "signup" ? "Create Account" : "Sign In";
  $("authError").textContent = "";
});

$("authForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("authError").textContent = "";
  const email = $("authEmail").value.trim().toLowerCase();
  const password = $("authPass").value;
  $("btnAuthSubmit").disabled = true;
  try {
    if (authMode === "signup") {
      const { data, error } = await supabase.auth.signUp({
        email,
        password,
        options: { emailRedirectTo: window.location.origin + window.location.pathname },
      });
      if (error) throw error;
      if (data.session) {
        await checkSessionAndBoot();
      } else {
        $("authNote").innerHTML = `<span style="color:var(--ok);font-weight:600">Check your inbox (${esc(email)}) and click the confirmation link, then sign in here.</span>`;
      }
    } else {
      const { error } = await supabase.auth.signInWithPassword({ email, password });
      if (error) throw error;
      await checkSessionAndBoot();
    }
  } catch (err) {
    $("authError").textContent = err.message || String(err);
  } finally {
    $("btnAuthSubmit").disabled = false;
  }
});

$("btnSignOut").addEventListener("click", async () => {
  await supabase.auth.signOut();
  location.reload();
});
$("btnUnauthSignOut").addEventListener("click", async () => {
  await supabase.auth.signOut();
  location.reload();
});
$("btnRecheckAuth").addEventListener("click", () => checkSessionAndBoot());

async function checkSessionAndBoot() {
  const { data: { session } } = await supabase.auth.getSession();
  if (!session) {
    $("authView").classList.remove("hidden");
    $("unauthView").classList.add("hidden");
    $("appView").classList.add("hidden");
    return;
  }
  const { data: prof, error } = await supabase.rpc("ensure_my_profile");
  if (error || !prof || !prof.authorized) {
    $("authView").classList.add("hidden");
    $("appView").classList.add("hidden");
    $("unauthView").classList.remove("hidden");
    $("unauthReason").textContent = (prof && prof.reason) || (error && error.message) || "Access not yet granted.";
    return;
  }
  profile = prof;
  $("authView").classList.add("hidden");
  $("unauthView").classList.add("hidden");
  $("appView").classList.remove("hidden");
  applyRolePermissions();
  await loadRobots();
}

function applyRolePermissions() {
  const roleNames = { master: "MASTER", client_admin: "CLIENT ADMIN", editor: "EDITOR", operator: "OPERATOR" };
  $("userRolePill").textContent = roleNames[profile.role] || profile.role.toUpperCase();
  $("userRolePill").classList.toggle("master", isMaster());
  $("userEmailLabel").textContent = profile.email;

  $("navKeys").classList.toggle("hidden", !canManageKeys());
  $("navFleet").classList.toggle("hidden", !(isMaster() || profile.role === "client_admin"));
  $("masterFleetBtns").classList.toggle("hidden", !isMaster());
  $("usersSection").classList.toggle("hidden", !isMaster());
  $("btnClearAudit").classList.toggle("hidden", !isMaster());
  $("btnReloadBrain").classList.toggle("hidden", !canManageKeys());

  $("btnNewFact").disabled = !canEditContent();
  $("btnSavePersona").disabled = !canEditContent();
  $("btnSaveGames").disabled = !canEditContent();
  $("lblUploadPuzzle").classList.toggle("hidden", !canEditContent());
}

// ---- Navigation ----
$("mainNav").addEventListener("click", (e) => {
  const btn = e.target.closest(".nav-item");
  if (!btn) return;
  document.querySelectorAll(".nav-item").forEach((n) => n.classList.toggle("active", n === btn));
  document.querySelectorAll(".page").forEach((p) => p.classList.toggle("active", p.id === btn.dataset.page));
  if (btn.dataset.page === "fleet") loadFleetAndUsers();
  if (btn.dataset.page === "audit") loadAudit();
});

// ---- Robot Switcher & Realtime Wiring ----
async function loadRobots() {
  const { data } = await supabase.from("robots").select("*").order("id");
  robots = data || [];
  const sel = $("selRobot");
  if (!robots.length) {
    sel.innerHTML = `<option value="">No robots accessible</option>`;
    return;
  }
  if (!robots.some((r) => r.id === activeRobotId)) {
    activeRobotId = robots[0].id;
  }
  localStorage.setItem("cyno_active_robot", activeRobotId);
  sel.innerHTML = robots.map((r) => `<option value="${esc(r.id)}">${esc(r.id)} · v${esc(r.version)} (${esc(r.organization)})</option>`).join("");
  sel.value = activeRobotId;
  await bindActiveRobot();
}

$("selRobot").addEventListener("change", async () => {
  activeRobotId = $("selRobot").value;
  localStorage.setItem("cyno_active_robot", activeRobotId);
  await bindActiveRobot();
});

async function bindActiveRobot() {
  if (!activeRobotId) return;
  const rob = robots.find((r) => r.id === activeRobotId);
  $("ovRobotTitle").textContent = rob ? rob.name : activeRobotId;
  $("ovRobotMeta").textContent = rob ? `Unit ${rob.id} · Version ${rob.version} · ${rob.organization}` : activeRobotId;
  $("stRev").textContent = `#${rob ? rob.revision : 1}`;

  if (liveChan) { await supabase.removeChannel(liveChan); liveChan = null; }
  if (dbChan) { await supabase.removeChannel(dbChan); dbChan = null; }
  clearInterval(watchTimer);

  // Auto Realtime telemetry & 15s watch broadcasts are paused by default (autoLiveSync=false)
  // to keep Supabase free-tier quota usage near zero; Knowledge Base editing & sync stays active.
  if (CFG.autoLiveSync) {
    liveChan = supabase.channel(`cyno-live:${activeRobotId}`);
    liveChan.subscribe((status) => {
      if (status === "SUBSCRIBED") pokeRobot("admin_watching");
    });
    watchTimer = setInterval(() => {
      if (!document.hidden) pokeRobot("admin_watching");
    }, 15000);

    dbChan = supabase
      .channel(`cyno-db:${activeRobotId}`)
      .on("postgres_changes", { event: "*", schema: "public", table: "robot_telemetry", filter: `robot_id=eq.${activeRobotId}` }, (payload) => {
        if (payload.new) { telemetry = payload.new; renderTelemetry(); }
      })
      .on("postgres_changes", { event: "*", schema: "public", table: "robots", filter: `id=eq.${activeRobotId}` }, (payload) => {
        if (payload.new) {
          const idx = robots.findIndex((r) => r.id === activeRobotId);
          if (idx >= 0) robots[idx] = payload.new;
          $("stRev").textContent = `#${payload.new.revision}`;
          loadRobotBundle();
        }
      })
      .subscribe();
  }

  await Promise.all([loadTelemetry(), loadRobotBundle()]);
}

async function loadTelemetry() {
  const { data } = await supabase.from("robot_telemetry").select("*").eq("robot_id", activeRobotId).maybeSingle();
  telemetry = data || null;
  renderTelemetry();
}

async function loadRobotBundle() {
  const [kbRes, cfgRes, medRes] = await Promise.all([
    supabase.from("kb_entries").select("*").eq("robot_id", activeRobotId).eq("deleted", false).order("sort_order").order("id"),
    supabase.from("robot_config").select("*").eq("robot_id", activeRobotId),
    supabase.from("robot_media").select("*").eq("robot_id", activeRobotId).order("name"),
  ]);
  kbEntries = kbRes.data || [];
  configs = {};
  (cfgRes.data || []).forEach((row) => { configs[row.section] = row.payload || {}; });
  mediaItems = medRes.data || [];

  renderKnowledge();
  renderPersona();
  renderGames();
  renderControlsFromConfig();
}

// ---- Overview & Telemetry Rendering ----
function renderTelemetry() {
  const rob = robots.find((r) => r.id === activeRobotId);
  const cloudRev = rob ? rob.revision : 1;
  $("stRev").textContent = `#${cloudRev}`;

  if (!CFG.autoLiveSync) {
    $("sideDot").className = "dot on";
    $("sideState").textContent = `KB-Only Sync · rev #${cloudRev}`;
    $("heroTitle").textContent = "Knowledge Base Cloud Mode (Quota Saver)";
    $("heroSub").textContent = "Continuous live telemetry sync is paused to save Supabase quota. Edit facts anytime — Cynobot syncs KB changes on startup or when you click Sync Now on the laptop.";
    $("stRevNote").textContent = `Cloud KB rev #${cloudRev} · Auto telemetry paused`;
    return;
  }

  if (!telemetry || !telemetry.online_at) {
    $("sideDot").className = "dot";
    $("sideState").textContent = "No heartbeat yet";
    $("heroTitle").textContent = "Robot laptop hasn't connected yet";
    $("heroSub").textContent = "Start Cynobot on the laptop; any edits you make here are saved in Supabase and will sync automatically when it comes online.";
    $("stRevNote").textContent = "Waiting for initial sync";
    return;
  }

  const ageSecs = Math.max(0, (Date.now() - new Date(telemetry.online_at).getTime()) / 1000);
  const online = ageSecs < 65;
  const st = telemetry.state || {};
  const stats = telemetry.stats || {};
  const sys = telemetry.system || {};
  const wk = telemetry.wake || {};
  const live = st.voice_status === "LIVE";

  $("sideDot").className = online ? (live ? "dot on" : "dot on") : "dot warn";
  $("sideState").textContent = !online
    ? `Offline · ${fmtDur(ageSecs)} ago`
    : live ? "Online · Speaking/Live" : (wk.ready ? "Online · Standby" : "Online · Ready");

  $("heroTitle").textContent = !online
    ? "Cynobot laptop is currently offline"
    : live ? "Cynobot is in a live conversation" : "Cynobot is online in standby";
  $("heroSub").textContent = !online
    ? `Last heartbeat ${fmtDur(ageSecs)} ago (${sys.os || "Robot"}). Cloud edits queue safely until Wi-Fi reconnects.`
    : `Uptime ${fmtDur(stats.uptime_s)} · ${sys.os || ""} · ${sys.kiosk_open ? "Chest Kiosk Locked" : "Unlocked window"}`;

  $("stMode").textContent = !online ? "Offline" : (live ? "Gemini Live" : "Standby");
  $("stModeNote").textContent = `${st.expression || "IDLE"} · ${st.theme || "RED"} theme`;
  $("stRevNote").textContent = telemetry.local_revision === cloudRev
    ? `Robot synced (#${telemetry.local_revision})`
    : `Robot at #${telemetry.local_revision || 0} (syncing…)`;
  $("stDelay").textContent = stats.avg_delay_s != null ? `${Number(stats.avg_delay_s).toFixed(1)}s` : "—";
  $("stDelayNote").textContent = stats.last_delay_s != null ? `Last ${Number(stats.last_delay_s).toFixed(1)}s` : "Average latency";
  $("stSessions").textContent = stats.sessions ?? 0;
  $("stWakeNote").textContent = `${stats.wake_triggers ?? 0} wake-word triggers`;
  $("stTurns").textContent = stats.turns ?? 0;
  $("stKbNote").textContent = `${stats.kb_lookups ?? 0} matched KB facts`;
  $("stCpu").textContent = sys.cpu != null ? `${Math.round(sys.cpu)}% CPU` : "—";
  $("stMemNote").textContent = sys.mem_used_gb != null
    ? `RAM ${sys.mem_used_gb} / ${sys.mem_total_gb} GB (${Math.round(sys.mem_percent || 0)}%)`
    : "RAM —";

  $("ovUserSaid").textContent = st.user_text ? `“${st.user_text}”` : "—";
  $("ovBotSaid").textContent = st.last_spoken_text || "—";

  // Update Mic meter in Live Controls
  const mic = wk.mic || {};
  const rms = Number(mic.rms || 0);
  const gate = Number(mic.gate ?? (wk.settings && wk.settings.mic_gate) ?? 0.015);
  $("lblMicRms").textContent = `RMS ${rms.toFixed(3)} / Gate ${gate.toFixed(3)}`;
  $("micFill").style.width = `${Math.min(100, (rms / 0.12) * 100)}%`;
  $("micGateTick").style.left = `${Math.min(100, (gate / 0.12) * 100)}%`;

  // Update Remote Key Pool
  renderRemoteKeys(telemetry.keys_masked);
}

// ---- Remote Commands Helper ----
async function sendCommand(action, payload = {}, successMsg = "Command sent to robot") {
  const { error } = await supabase.rpc("enqueue_robot_command", {
    p_robot_id: activeRobotId,
    p_action: action,
    p_payload: payload,
  });
  if (error) { toast(error.message); return false; }
  pokeRobot("command_queued");
  toast(successMsg);
  return true;
}

$("btnForceSync").addEventListener("click", () => sendCommand("force_sync", {}, "Sync requested"));
$("btnReloadBrain").addEventListener("click", () => sendCommand("restart_server", {}, "Reloading keys & greeting on robot"));

// ---- Knowledge Base Engine (Matches cyno/knowledge.py) ----
function suggestKeywords(title) {
  const words = (String(title || "").toLowerCase().match(/[a-z]+/g) || []).filter((w) => !STOPWORDS.has(w) && w.length > 2);
  const phrase = String(title || "").toLowerCase().trim();
  return [...new Set([...(phrase.includes(" ") ? [phrase] : []), ...words])];
}

function searchScored(query, confirmedOnly = true) {
  const qLower = String(query || "").toLowerCase();
  const words = new Set(qLower.match(/[a-z]+/g) || []);
  const pool = confirmedOnly ? kbEntries.filter((e) => e.verified !== false) : kbEntries;
  const scored = [];
  for (const e of pool) {
    let score = 0;
    for (const k of e.keywords || []) {
      if (k.includes(" ") && qLower.includes(k)) score += 2;
      else if (words.has(k)) score += 1;
    }
    if (e.title && qLower.includes(e.title.toLowerCase())) score += 3;
    if (score > 0) scored.push([score, e]);
  }
  scored.sort((a, b) => b[0] - a[0]);
  return scored.slice(0, 3);
}

function findOverlaps(id, title, rawKeywords) {
  const kws = String(rawKeywords || "").split(",").map((k) => k.trim().toLowerCase()).filter(Boolean);
  const mine = new Set([...kws, ...suggestKeywords(title)]);
  return kbEntries
    .filter((e) => e.id !== id && (e.keywords || []).concat(suggestKeywords(e.title)).some((k) => mine.has(k.toLowerCase())))
    .map((e) => e.title);
}

$("btnTestQ").addEventListener("click", () => {
  const q = $("fTestQ").value.trim();
  if (!q) return;
  const strict = (configs.assistant?.strict ?? true) !== false;
  const hits = searchScored(q, strict);
  if (!hits.length) {
    $("testQResult").innerHTML = `<span style="color:var(--warn)">No confirmed fact matched — in strict mode Cynobot will direct the visitor to the front desk.</span>`;
  } else {
    $("testQResult").innerHTML = hits.map(([sc, e]) => `<b>${esc(e.title)}</b> (score ${sc}): ${esc(e.answer.slice(0, 140))}${e.answer.length > 140 ? "…" : ""}`).join("<br/>");
  }
});

$("fKbSearch").addEventListener("input", renderKnowledge);

function renderKnowledge() {
  const q = $("fKbSearch").value.trim().toLowerCase();
  const filtered = !q ? kbEntries : kbEntries.filter((e) =>
    e.title.toLowerCase().includes(q) ||
    e.answer.toLowerCase().includes(q) ||
    (e.keywords || []).some((k) => k.toLowerCase().includes(q))
  );
  $("kbCountHeading").textContent = `Facts (${filtered.length} of ${kbEntries.length})`;
  const box = $("kbList");
  if (!filtered.length) {
    box.innerHTML = `<div class="row"><div class="row-sub">No facts match your filter.</div></div>`;
    return;
  }
  box.innerHTML = filtered.map((e) => `
    <div class="row">
      <div class="row-main">
        <div class="row-title">
          ${esc(e.title)}
          <span class="tag ${e.verified !== false ? "ok" : "warn"}">${e.verified !== false ? "Confirmed" : "Unconfirmed"}</span>
          ${e.image ? `<span class="tag">🖼 ${esc(e.image)}</span>` : ""}
          ${e.link ? `<span class="tag">QR</span>` : ""}
        </div>
        <div class="row-sub">${esc(e.answer)}</div>
        <div class="row-sub" style="margin-top:4px;opacity:0.75">Keywords: ${(e.keywords || []).map(esc).join(", ")}</div>
      </div>
      <div class="btn-row">
        <button class="btn" data-edit-fact="${esc(e.id)}">${canEditContent() ? "Edit" : "View"}</button>
      </div>
    </div>
  `).join("");

  box.querySelectorAll("[data-edit-fact]").forEach((b) => b.addEventListener("click", () => {
    const entry = kbEntries.find((x) => x.id === b.dataset.editFact);
    if (entry) openFactModal(entry);
  }));
}

function openFactModal(entry = null) {
  $("factModalTitle").textContent = !entry ? "Add Fact" : (canEditContent() ? "Edit Fact" : "Fact Details");
  $("mFactId").value = entry ? entry.id : "";
  $("mFactTitle").value = entry ? entry.title : "";
  $("mFactIcon").value = entry ? (entry.icon || "") : "";
  $("mFactAnswer").value = entry ? entry.answer : "";
  $("mFactKeywords").value = entry ? (entry.keywords || []).join(", ") : "";
  $("mFactLink").value = entry ? (entry.link || "") : "";
  $("mFactSource").value = entry ? (entry.source || "") : "";
  $("mFactVerified").checked = entry ? entry.verified !== false : true;
  $("mFactFile").value = "";

  const cardImgs = mediaItems.filter((m) => m.kind === "card").map((m) => m.name);
  if (entry && entry.image && !cardImgs.includes(entry.image)) cardImgs.push(entry.image);
  $("mFactImage").innerHTML = `<option value="">None</option>` + cardImgs.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
  $("mFactImage").value = entry ? (entry.image || "") : "";

  $("btnDeleteFact").classList.toggle("hidden", !(entry && canDeleteContent()));
  $("btnSaveFact").classList.toggle("hidden", !canEditContent());
  updateOverlapPreview();
  $("factModal").classList.remove("hidden");
}

function updateOverlapPreview() {
  const overlaps = findOverlaps($("mFactId").value, $("mFactTitle").value, $("mFactKeywords").value);
  $("mOverlapWarn").textContent = overlaps.length ? `Shares keywords with: ${overlaps.join(", ")}` : "";
}
$("mFactTitle").addEventListener("input", updateOverlapPreview);
$("mFactKeywords").addEventListener("input", updateOverlapPreview);
$("btnNewFact").addEventListener("click", () => openFactModal(null));
$("btnCancelFact").addEventListener("click", () => $("factModal").classList.add("hidden"));

async function uploadBrowserMedia(file, kind) {
  const safeName = file.name.replace(/[^a-zA-Z0-9._-]/g, "-");
  const folder = kind === "puzzle" ? "puzzles" : "cards";
  const storagePath = `${activeRobotId}/${folder}/${safeName}`;
  const buf = await file.arrayBuffer();
  const hash = await sha256Hex(buf);

  const { error: upErr } = await supabase.storage.from("cyno-media").upload(storagePath, file, {
    upsert: true,
    contentType: file.type || "application/octet-stream",
  });
  if (upErr) throw upErr;

  const { error: dbErr } = await supabase.from("robot_media").upsert({
    robot_id: activeRobotId,
    kind,
    name: safeName,
    storage_path: storagePath,
    sha256: hash,
    size_bytes: buf.byteLength,
    updated_at: new Date().toISOString(),
  });
  if (dbErr) throw dbErr;
  return safeName;
}

$("factForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!canEditContent()) return;
  const title = $("mFactTitle").value.trim();
  const answer = $("mFactAnswer").value.trim();
  const link = $("mFactLink").value.trim();
  if (link && !/^(https?:\/\/|mailto:)/i.test(link)) {
    return toast("QR link must start with https://, http://, or mailto:");
  }

  $("btnSaveFact").disabled = true;
  try {
    let imageName = $("mFactImage").value;
    const file = $("mFactFile").files[0];
    if (file) {
      imageName = await uploadBrowserMedia(file, "card");
    }

    let id = $("mFactId").value.trim();
    let sortOrder = kbEntries.length + 1;
    if (!id) {
      const base = title.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "") || "fact";
      id = base;
      let n = 2;
      const taken = new Set(kbEntries.map((x) => x.id));
      while (taken.has(id)) { id = `${base}_${n++}`; }
    } else {
      const existing = kbEntries.find((x) => x.id === id);
      if (existing) sortOrder = existing.sort_order || sortOrder;
    }

    const rawKw = $("mFactKeywords").value.split(",").map((k) => k.trim().toLowerCase()).filter(Boolean);
    const keywords = rawKw.length ? rawKw : suggestKeywords(title);

    const { error } = await supabase.from("kb_entries").upsert({
      robot_id: activeRobotId,
      id,
      title,
      keywords,
      answer,
      source: $("mFactSource").value.trim() || "Added in Cloud Admin",
      verified: $("mFactVerified").checked,
      icon: $("mFactIcon").value,
      image: imageName,
      link,
      sort_order: sortOrder,
      deleted: false,
      updated_by: profile.email,
      updated_at: new Date().toISOString(),
    });
    if (error) throw error;

    await logAudit("upsert_fact", "kb_entries", id, `Saved fact "${title}"`);
    pokeRobot("kb_changed");
    $("factModal").classList.add("hidden");
    toast("Fact saved & pushed to robot");
    await loadRobotBundle();
  } catch (err) {
    toast(err.message || String(err));
  } finally {
    $("btnSaveFact").disabled = false;
  }
});

$("btnDeleteFact").addEventListener("click", async () => {
  if (!canDeleteContent()) return;
  const id = $("mFactId").value;
  if (!id || !confirm("Delete this fact from the Knowledge Base?")) return;
  const { error } = await supabase.from("kb_entries").delete().eq("robot_id", activeRobotId).eq("id", id);
  if (error) return toast(error.message);
  await logAudit("delete_fact", "kb_entries", id, `Deleted fact "${id}"`);
  pokeRobot("kb_changed");
  $("factModal").classList.add("hidden");
  toast("Fact deleted");
  await loadRobotBundle();
});

// ---- Persona ----
function renderPersona() {
  const a = configs.assistant || {};
  $("fGreeting").value = a.greeting || "A visitor just walked up. Welcome them to IIT in one short sentence and ask how you can help.";
  $("fInstructions").value = a.instructions || "";
  $("swStrict").checked = a.strict !== false;
  $("swOnTopic").checked = Boolean(a.on_topic);
  $("swSocial").checked = a.social !== false;
}

$("btnSavePersona").addEventListener("click", async () => {
  if (!canEditContent()) return;
  const payload = {
    greeting: $("fGreeting").value.trim(),
    instructions: $("fInstructions").value.trim(),
    strict: $("swStrict").checked,
    on_topic: $("swOnTopic").checked,
    social: $("swSocial").checked,
  };
  const { error } = await supabase.from("robot_config").upsert({
    robot_id: activeRobotId,
    section: "assistant",
    payload,
    updated_by: profile.email,
    updated_at: new Date().toISOString(),
  });
  if (error) return toast(error.message);
  await logAudit("save_persona", "robot_config", "assistant", "Updated assistant persona & rules");
  await sendCommand("prepare_greeting", {}, "Persona saved & greeting refreshing on robot");
  configs.assistant = payload;
});

// ---- Wire Ops Panels (Games, Live Controls, API Keys, Fleet, Audit) ----
const {
  renderGames,
  renderControlsFromConfig,
  renderRemoteKeys,
  loadFleetAndUsers,
  loadAudit,
} = initOpsPanels({
  supabase,
  CFG,
  $,
  esc,
  toast,
  logAudit,
  pokeRobot,
  sendCommand,
  loadRobots,
  loadRobotBundle,
  uploadBrowserMedia,
  mediaPublicUrl,
  canEditContent,
  canDeleteContent,
  canManageKeys,
  isMaster,
  getProfile: () => profile,
  getRobots: () => robots,
  setRobots: (r) => { robots = r; },
  getActiveRobotId: () => activeRobotId,
  getConfigs: () => configs,
  getMediaItems: () => mediaItems,
});

// ---- Boot ----
checkSessionAndBoot();
