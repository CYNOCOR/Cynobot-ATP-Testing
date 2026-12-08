// Cyno Cloud Control — Games, Live Controls, API Keys, Fleet & Audit panels
const GAMES_META = [
  ["riddles", "Brain Riddles", "Five quick riddles on the chest touchscreen."],
  ["memory", "Memory Match", "Flip cards and find matching pairs."],
  ["puzzle", "Picture Puzzle", "Slide scrambled campus pictures back together."],
  ["degree", "Find Your Degree", "Interactive IIT programme match quiz."],
  ["runner", "Cyno Run", "Endless neon runner game."],
  ["wordchain", "Word Chain (Voice)", "Spoken A–Z word game powered by Gemini Live."],
];

export function initOpsPanels(ctx) {
  const {
    supabase, CFG, $, esc, toast, logAudit, pokeRobot, sendCommand,
    loadRobots, loadRobotBundle, uploadBrowserMedia, mediaPublicUrl,
    canEditContent, canDeleteContent, canManageKeys, isMaster,
    getProfile, getRobots, setRobots, getActiveRobotId, getConfigs, getMediaItems,
  } = ctx;

  // ---- Games & Puzzles ----
  function renderGames() {
    const configs = getConfigs();
    const mediaItems = getMediaItems();
    const g = configs.games || {};
    const map = g.games || {};
    $("swGamesMaster").checked = g.enabled !== false;
    $("swGameSound").checked = g.sound !== false;
    $("fGameLimit").value = g.time_limit_secs || 120;
    $("fGameIdle").value = g.idle_secs || 30;

    $("gamesToggleRows").innerHTML = GAMES_META.map(([id, title, sub]) => `
      <div class="row">
        <div class="row-main"><div class="row-title">${esc(title)}</div><div class="row-sub">${esc(sub)}</div></div>
        <label class="switch"><input type="checkbox" data-game-sw="${id}" ${map[id] !== false ? "checked" : ""} /><span></span></label>
      </div>
    `).join("");

    const puzzles = mediaItems.filter((m) => m.kind === "puzzle");
    const grid = $("puzzleGrid");
    if (!puzzles.length) {
      grid.innerHTML = `<div class="row-sub">No puzzle images uploaded yet.</div>`;
      return;
    }
    grid.innerHTML = puzzles.map((m) => `
      <div class="thumb">
        <img src="${esc(mediaPublicUrl(m.storage_path))}" alt="${esc(m.name)}" loading="lazy" />
        <div class="thumb-foot">
          <span title="${esc(m.name)}">${esc(m.name)}</span>
          ${canDeleteContent() ? `<button class="btn danger" style="padding:2px 7px;font-size:11px" data-del-puz="${esc(m.name)}" data-path="${esc(m.storage_path)}">×</button>` : ""}
        </div>
      </div>
    `).join("");

    grid.querySelectorAll("[data-del-puz]").forEach((b) => b.addEventListener("click", async () => {
      if (!confirm(`Remove puzzle image "${b.dataset.delPuz}"?`)) return;
      await supabase.storage.from("cyno-media").remove([b.dataset.path]);
      const { error } = await supabase.from("robot_media").delete().eq("robot_id", getActiveRobotId()).eq("kind", "puzzle").eq("name", b.dataset.delPuz);
      if (error) return toast(error.message);
      await logAudit("delete_puzzle", "robot_media", b.dataset.delPuz, `Removed puzzle image ${b.dataset.delPuz}`);
      pokeRobot("config_changed");
      toast("Puzzle image removed");
      await loadRobotBundle();
    }));
  }

  $("btnSaveGames").addEventListener("click", async () => {
    if (!canEditContent()) return;
    const gameMap = {};
    document.querySelectorAll("[data-game-sw]").forEach((el) => { gameMap[el.dataset.gameSw] = el.checked; });
    const payload = {
      enabled: $("swGamesMaster").checked,
      games: gameMap,
      sound: $("swGameSound").checked,
      time_limit_secs: Number($("fGameLimit").value) || 120,
      idle_secs: Number($("fGameIdle").value) || 30,
    };
    const { error } = await supabase.from("robot_config").upsert({
      robot_id: getActiveRobotId(),
      section: "games",
      payload,
      updated_by: getProfile().email,
      updated_at: new Date().toISOString(),
    });
    if (error) return toast(error.message);
    await logAudit("save_games", "robot_config", "games", "Updated Chest games configuration");
    pokeRobot("config_changed");
    toast("Games settings saved & pushed");
  });

  $("filePuzzle").addEventListener("change", async (e) => {
    if (!canEditContent()) return;
    const files = [...(e.target.files || [])];
    if (!files.length) return;
    toast("Uploading puzzle image(s)…");
    try {
      for (const f of files) await uploadBrowserMedia(f, "puzzle");
      await logAudit("upload_puzzle", "robot_media", files.map((f) => f.name).join(","), `Uploaded ${files.length} puzzle image(s)`);
      pokeRobot("config_changed");
      toast("Puzzle image(s) uploaded");
      await loadRobotBundle();
    } catch (err) {
      toast(err.message || String(err));
    } finally {
      e.target.value = "";
    }
  });

  // ---- Live Controls ----
  function renderControlsFromConfig() {
    const configs = getConfigs();
    const d = configs.display || {};
    const life = d.face_life || {};
    const w = configs.wake || {};
    $("selRemoteScene").value = d.chest_scene || "auto";
    $("selRemoteEyes").value = life.eyes || "rings";
    $("swRemoteCalm").checked = Boolean(life.calm);

    $("swWakeEn").checked = w.enabled !== false;
    $("rngMicGate").value = w.mic_gate ?? 0.015;
    $("valMicGate").textContent = Number($("rngMicGate").value).toFixed(3);
    $("rngIdleSecs").value = w.idle_secs ?? 25;
    $("valIdleSecs").textContent = $("rngIdleSecs").value;
    $("swWakeRnn").checked = w.noise_suppression !== false;
    $("swWakeHalf").checked = Boolean(w.no_interruptions);
  }

  $("rngMicGate").addEventListener("input", () => { $("valMicGate").textContent = Number($("rngMicGate").value).toFixed(3); });
  $("rngIdleSecs").addEventListener("input", () => { $("valIdleSecs").textContent = $("rngIdleSecs").value; });

  $("btnRemoteLock").addEventListener("click", () => sendCommand("open_kiosk", {}, "Opening locked Chest kiosk on robot"));
  $("btnRemoteUnlock").addEventListener("click", () => sendCommand("close_kiosk", {}, "Unlocking & closing Chest kiosk"));

  document.querySelectorAll("[data-rcmd]").forEach((b) => b.addEventListener("click", () => {
    const map = {
      open_chest: ["open_display", { page: "chest", fullscreen: false }, "Opening Chest window"],
      close_chest: ["close_display", { page: "chest" }, "Closing Chest window"],
      open_face_full: ["open_display", { page: "face", fullscreen: true }, "Opening Face display fullscreen"],
      open_face: ["open_display", { page: "face", fullscreen: false }, "Opening Face window"],
      close_face: ["close_display", { page: "face" }, "Closing Face window"],
    };
    const item = map[b.dataset.rcmd];
    if (item) sendCommand(item[0], item[1], item[2]);
  }));

  $("selRemoteScene").addEventListener("change", () => sendCommand("set_chest_scene", { value: $("selRemoteScene").value }, "Chest background updated"));
  $("segRemoteExpr").addEventListener("click", (e) => {
    const v = e.target.dataset.v;
    if (!v) return;
    [...$("segRemoteExpr").children].forEach((b) => b.classList.toggle("on", b.dataset.v === v));
    sendCommand("set_state", { expression: v }, `Expression -> ${v}`);
  });
  $("segRemoteTheme").addEventListener("click", (e) => {
    const v = e.target.dataset.v;
    if (!v) return;
    [...$("segRemoteTheme").children].forEach((b) => b.classList.toggle("on", b.dataset.v === v));
    sendCommand("set_state", { theme: v }, `Theme -> ${v}`);
  });
  $("selRemoteEyes").addEventListener("change", () => sendCommand("set_face_life", { eyes: $("selRemoteEyes").value }, "Eye style updated"));
  $("swRemoteCalm").addEventListener("change", () => sendCommand("set_face_life", { calm: $("swRemoteCalm").checked }, "Calm face updated"));

  $("btnSaveWake").addEventListener("click", () => {
    sendCommand("set_wake", {
      enabled: $("swWakeEn").checked,
      mic_gate: Number($("rngMicGate").value),
      idle_secs: Number($("rngIdleSecs").value),
      noise_suppression: $("swWakeRnn").checked,
      no_interruptions: $("swWakeHalf").checked,
    }, "Wake & crowd filter applied live");
  });

  // ---- Remote API Keys ----
  function renderRemoteKeys(pool) {
    const box = $("remoteKeyList");
    if (!pool || !pool.keys || !pool.keys.length) {
      box.innerHTML = `<div class="row"><div class="row-sub">No API keys reported yet (or robot is offline).</div></div>`;
      return;
    }
    const u = pool.usage_today || {};
    $("remoteKeyHeading").textContent = `Failover Pool (${pool.healthy} of ${pool.total} ready · Today: ${((u.tokens || 0) / 1000).toFixed(1)}k tokens)`;
    box.innerHTML = pool.keys.map((k) => {
      const ok = k.status === "active" || k.status === "ready";
      return `<div class="row">
        <div class="row-main">
          <div class="row-title">${esc(k.label)} <code>${esc(k.hint)}</code>${k.primary ? " · Primary" : ""}</div>
          <div class="row-sub">${k.sessions || 0} sessions · ${k.turns || 0} turns · ${((k.tokens || 0) / 1000).toFixed(1)}k tokens</div>
        </div>
        <div class="btn-row">
          <span class="tag ${ok ? "ok" : "warn"}">${esc(k.status)}</span>
          ${canManageKeys() ? `<button class="btn danger" data-rm-rkey="${k.index}">Remove</button>` : ""}
        </div>
      </div>`;
    }).join("");
    box.querySelectorAll("[data-rm-rkey]").forEach((b) => b.addEventListener("click", () => {
      if (!confirm("Remove this Gemini API key from the robot's .env?")) return;
      sendCommand("remove_api_key", { index: Number(b.dataset.rmRkey) }, "Removing API key on robot");
    }));
  }

  $("btnPushKeys").addEventListener("click", async () => {
    const keys = $("fRemoteBackupKeys").value.trim();
    if (!keys) return toast("Paste at least one Gemini API key");
    const ok = await sendCommand("add_backup_keys", { keys }, "Backup key(s) queued — scrubbing upon robot receipt");
    if (ok) $("fRemoteBackupKeys").value = "";
  });
  $("btnRemoteResetKeys").addEventListener("click", () => sendCommand("reset_api_keys", {}, "Resetting key cooldowns on robot"));

  // ---- Fleet & Access Control (Master) ----
  async function loadFleetAndUsers() {
    const { data: robs } = await supabase.from("robots").select("*").order("id");
    setRobots(robs || []);
    const robots = getRobots();
    $("fleetList").innerHTML = robots.map((r) => `
      <div class="row">
        <div class="row-main">
          <div class="row-title">${esc(r.name)} <code>${esc(r.id)}</code> <span class="tag">v${esc(r.version)}</span></div>
          <div class="row-sub">${esc(r.organization)} · Revision #${r.revision} · Token <code>${esc(r.sync_token_hint || "set")}</code></div>
        </div>
        ${isMaster() ? `<div class="btn-row">
          <button class="btn" data-rot-rob="${esc(r.id)}" data-name="${esc(r.name)}" data-org="${esc(r.organization)}" data-ver="${esc(r.version)}">Rotate Token</button>
          ${r.id !== "iit-main" ? `<button class="btn danger" data-del-rob="${esc(r.id)}">Delete</button>` : ""}
        </div>` : ""}
      </div>
    `).join("");

    $("fleetList").querySelectorAll("[data-rot-rob]").forEach((b) => b.addEventListener("click", async () => {
      if (!confirm(`Rotate sync token for "${b.dataset.rotRob}"? You will need to paste the new token into that robot's .env.`)) return;
      const { data, error } = await supabase.rpc("register_or_rotate_robot", {
        p_id: b.dataset.rotRob,
        p_name: b.dataset.name,
        p_organization: b.dataset.org,
        p_version: b.dataset.ver,
        p_rotate_token: true,
      });
      if (error) return toast(error.message);
      showRobotTokenModal(data.robot_id, data.sync_token);
      loadFleetAndUsers();
    }));

    $("fleetList").querySelectorAll("[data-del-rob]").forEach((b) => b.addEventListener("click", async () => {
      if (!confirm(`Permanently delete robot "${b.dataset.delRob}" and all its cloud facts?`)) return;
      const { error } = await supabase.from("robots").delete().eq("id", b.dataset.delRob);
      if (error) return toast(error.message);
      toast("Robot deleted");
      await loadRobots();
      loadFleetAndUsers();
    }));

    if (!isMaster()) return;
    const profile = getProfile();
    const { data: usrs } = await supabase.from("admin_users").select("*").order("created_at");
    $("usersList").innerHTML = (usrs || []).map((u) => `
      <div class="row">
        <div class="row-main">
          <div class="row-title">
            ${esc(u.display_name || u.email)}
            <span class="role-pill ${u.role === "master" ? "master" : ""}">${esc(u.role)}</span>
            ${!u.active ? `<span class="tag warn">Disabled</span>` : ""}
            ${!u.user_id ? `<span class="tag">Pre-authorized (awaiting signup)</span>` : ""}
          </div>
          <div class="row-sub">${esc(u.email)} · Robots: <code>${esc((u.allowed_robots || []).join(", ") || "none")}</code></div>
        </div>
        <div class="btn-row">
          <button class="btn" data-edit-usr="${esc(u.email)}">Edit</button>
          ${u.email !== profile.email ? `<button class="btn danger" data-del-usr="${esc(u.email)}">Remove</button>` : ""}
        </div>
      </div>
    `).join("");

    $("usersList").querySelectorAll("[data-edit-usr]").forEach((b) => b.addEventListener("click", () => {
      const u = (usrs || []).find((x) => x.email === b.dataset.editUsr);
      if (u) openUserModal(u);
    }));
    $("usersList").querySelectorAll("[data-del-usr]").forEach((b) => b.addEventListener("click", async () => {
      if (!confirm(`Revoke access for ${b.dataset.delUsr}?`)) return;
      const { error } = await supabase.from("admin_users").delete().eq("email", b.dataset.delUsr);
      if (error) return toast(error.message);
      await logAudit("delete_user", "admin_users", b.dataset.delUsr, `Revoked access for ${b.dataset.delUsr}`);
      toast("User access removed");
      loadFleetAndUsers();
    }));
  }

  function showRobotTokenModal(robotId, rawToken) {
    $("robotModalTitle").textContent = `Robot Ready: ${robotId}`;
    $("robotForm").classList.add("hidden");
    $("robotTokenBox").classList.remove("hidden");
    $("robotEnvSnippet").textContent =
`SUPABASE_URL=${CFG.supabaseUrl}
SUPABASE_KEY=${CFG.supabasePublishableKey}
CYNO_ROBOT_ID=${robotId}
CYNO_ROBOT_TOKEN=${rawToken}`;
    $("robotModal").classList.remove("hidden");
  }

  $("btnOpenNewRobot").addEventListener("click", () => {
    const robots = getRobots();
    $("robotModalTitle").textContent = "Register Robot Unit";
    $("robotForm").reset();
    $("robotForm").classList.remove("hidden");
    $("robotTokenBox").classList.add("hidden");
    $("mRobClone").innerHTML = `<option value="">Start empty</option>` + robots.map((r) => `<option value="${esc(r.id)}" ${r.id === "iit-main" ? "selected" : ""}>Clone from ${esc(r.id)} (${esc(r.name)})</option>`).join("");
    $("robotModal").classList.remove("hidden");
  });
  $("btnCancelRobot").addEventListener("click", () => $("robotModal").classList.add("hidden"));
  $("btnDoneRobot").addEventListener("click", () => $("robotModal").classList.add("hidden"));
  $("btnCopyEnv").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("robotEnvSnippet").textContent);
    toast("Copied .env block");
  });

  $("robotForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const { data, error } = await supabase.rpc("register_or_rotate_robot", {
      p_id: $("mRobId").value.trim().toLowerCase(),
      p_name: $("mRobName").value.trim(),
      p_organization: $("mRobOrg").value.trim() || "IIT",
      p_version: $("mRobVer").value.trim() || "1.0",
      p_rotate_token: true,
      p_clone_from: $("mRobClone").value || null,
    });
    if (error) return toast(error.message);
    showRobotTokenModal(data.robot_id, data.sync_token);
    await loadRobots();
    loadFleetAndUsers();
  });

  function openUserModal(u = null) {
    const robots = getRobots();
    $("userModalTitle").textContent = u ? `Edit Access: ${u.email}` : "Grant User Access";
    $("mUsrEmail").value = u ? u.email : "";
    $("mUsrEmail").readOnly = Boolean(u);
    $("mUsrName").value = u ? (u.display_name || "") : "";
    $("mUsrRole").value = u ? u.role : "operator";
    $("mUsrActive").checked = u ? u.active !== false : true;

    const allowed = new Set(u ? (u.allowed_robots || []) : ["iit-main"]);
    $("mUsrRobotsChecks").innerHTML =
      `<label style="display:flex;align-items:center;gap:6px"><input type="checkbox" value="*" ${allowed.has("*") ? "checked" : ""} /> All Robots (*)</label>` +
      robots.map((r) => `<label style="display:flex;align-items:center;gap:6px"><input type="checkbox" value="${esc(r.id)}" ${allowed.has(r.id) ? "checked" : ""} /> <code>${esc(r.id)}</code></label>`).join("");

    $("userModal").classList.remove("hidden");
  }
  $("btnOpenNewUser").addEventListener("click", () => openUserModal(null));
  $("btnCancelUser").addEventListener("click", () => $("userModal").classList.add("hidden"));

  $("userForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const email = $("mUsrEmail").value.trim().toLowerCase();
    const role = $("mUsrRole").value;
    let allowedRobots = [...$("mUsrRobotsChecks").querySelectorAll("input:checked")].map((c) => c.value);
    if (role === "master") allowedRobots = ["*"];
    const { error } = await supabase.from("admin_users").upsert({
      email,
      display_name: $("mUsrName").value.trim() || email.split("@")[0],
      role,
      allowed_robots: allowedRobots,
      active: $("mUsrActive").checked,
      updated_at: new Date().toISOString(),
    });
    if (error) return toast(error.message);
    await logAudit("grant_access", "admin_users", email, `Set ${email} as ${role} on [${allowedRobots.join(",")}]`);
    $("userModal").classList.add("hidden");
    toast("User access saved");
    loadFleetAndUsers();
  });

  // ---- Audit Log ----
  async function loadAudit() {
    const q = supabase.from("audit_log").select("*").order("created_at", { ascending: false }).limit(80);
    if (!isMaster()) q.eq("robot_id", getActiveRobotId());
    const { data } = await q;
    const rows = data || [];
    $("auditList").innerHTML = !rows.length
      ? `<div class="row"><div class="row-sub">No audit entries yet.</div></div>`
      : rows.map((a) => `
        <div class="row">
          <div class="row-main">
            <div class="row-title">${esc(a.summary || a.action)} <span class="tag">${esc(a.robot_id)}</span></div>
            <div class="row-sub">${esc(a.actor_email)} (${esc(a.actor_role)}) · ${new Date(a.created_at).toLocaleString()}</div>
          </div>
        </div>
      `).join("");
  }
  $("btnRefreshAudit").addEventListener("click", loadAudit);
  $("btnClearAudit").addEventListener("click", async () => {
    if (!isMaster() || !confirm("Clear the audit log?")) return;
    const { error } = await supabase.from("audit_log").delete().gte("id", 0);
    if (error) return toast(error.message);
    toast("Audit log cleared");
    loadAudit();
  });

  return { renderGames, renderControlsFromConfig, renderRemoteKeys, loadFleetAndUsers, loadAudit };
}
