let STATE = null;
let MODAL_COURT_ID = null;
let EDIT_COURT_ID = null;
let GAME_INFO_DIRTY = false;
let GAME_INFO_EDITING = false;

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function setText(id, value) {
  const element = document.getElementById(id);
  if (element) element.textContent = value;
}

function syncGameInfoForm(settings) {
  if (!GAME_INFO_DIRTY && !GAME_INFO_EDITING) {
    document.getElementById("gameTitle").value = settings.game_title || "";
    document.getElementById("gameDate").value = settings.game_date || "";
    document.getElementById("gameStartTime").value = settings.game_start_time || "";
    document.getElementById("gameEndTime").value = settings.game_end_time || "";
    document.getElementById("gameLocation").value = settings.game_location || "";
    document.getElementById("gameDetails").value = settings.game_details || "";
  }
  setGameInfoLocked(Boolean(settings.game_info_saved) && !GAME_INFO_EDITING);
}

function setGameInfoLocked(locked) {
  document.querySelectorAll("#gameInfoFields input, #gameInfoFields textarea")
    .forEach((field) => { field.disabled = locked; });
  document.getElementById("gameInfoSaveButton").classList.toggle("hidden", locked);
  document.getElementById("gameInfoEditButton").classList.toggle("hidden", !locked);
}

function editGameInfo() {
  GAME_INFO_EDITING = true;
  setGameInfoLocked(false);
  const status = document.getElementById("gameInfoStatus");
  status.textContent = "";
  status.className = "game-info-status";
  document.getElementById("gameTitle").focus();
}

function renderBroadcastTicker(waitingCount, liveCourtCount, allPlayers) {
  const ticker = document.getElementById("broadcastTicker");
  if (!ticker) return;

  const playingNames = allPlayers
    .filter((player) => player.status === "PLAYING")
    .slice(0, 4)
    .map((player) => escapeHtml(player.name));

  const parts = [
    `${liveCourtCount} court${liveCourtCount === 1 ? "" : "s"} live`,
    `${waitingCount} player${waitingCount === 1 ? "" : "s"} waiting`,
  ];
  if (playingNames.length) parts.push(`On court: ${playingNames.join(" • ")}`);

  ticker.innerHTML = parts.map((part) => `<span>${part}</span>`).join("");
}

async function api(url, method = "GET", body = null) {
  const opts = { method, headers: { "Content-Type": "application/json" } };
  if (body) opts.body = JSON.stringify(body);
  const res = await fetch(url, opts);
  const data = await res.json();
  if (!res.ok) {
    alert(data.error || "An error occurred while processing.");
    throw new Error(data.error);
  }
  return data;
}

async function refresh() {
  STATE = await api("/api/state");
  render();
}

function pLabel(id) {
  const p = STATE.players[id];
  return p ? escapeHtml(p.name) : "Unknown";
}

function pName(id) {
  const p = STATE.players[id];
  return p ? p.name : "?";
}

function lockInRequest(player) {
  const partner = player.locked_partner_id && STATE.players[player.locked_partner_id];
  return partner ? `Lock-in request: ${escapeHtml(partner.name)}` : "";
}

function renderStagedTeam(ids, courtId) {
  if (!ids.length) return `<span class="staged-empty">Open slot</span>`;
  return ids.map((id) => {
    const player = STATE.players[id];
    if (!player) return "Unknown";
    const isPaused = player.status === "PAUSED";
    return `
      <span class="staged-player">
        <span>${escapeHtml(player.name)}</span>
        <button type="button"
          class="staged-pause ${isPaused ? "paused" : ""}"
          data-action="toggle-pause"
          data-player-id="${player.id}"
          title="${isPaused ? "Resume player" : "Pause and exclude from re-roll"}"
          aria-label="${isPaused ? "Resume " : "Pause "}${escapeHtml(player.name)}">
          ${isPaused ? "Resume" : "Pause"}
        </button>
      </span>
    `;
  }).join("");
}

function announceCourt(courtName, teamA, teamB) {
  if (!("speechSynthesis" in window)) return;
  const msg = `DINKCVL. ${courtName}. ${teamA.map(pName).join(" and ")} versus ${teamB.map(pName).join(" and ")}.`;
  const speech = new SpeechSynthesisUtterance(msg);
  speech.rate = 1.0;
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(speech);
}

function render() {
  document.getElementById("modeSelect").value = STATE.settings.mode;
  document.getElementById("courtCountSelect").value = STATE.settings.court_count;
  syncGameInfoForm(STATE.settings);

  const allPlayers = Object.values(STATE.players);
  const pending = allPlayers.filter((player) => player.status === "PENDING");
  const waitingCount = allPlayers.filter((p) => p.status === "WAITING").length;
  const playingCount = allPlayers.filter((p) => p.status === "PLAYING").length;
  const liveCourtCount = STATE.courts.filter((c) => c.status === "IN_PROGRESS").length;

  setText("waitingSummary", waitingCount);
  setText("playingSummary", playingCount);
  setText("courtSummary", liveCourtCount);
  setText("matchSummary", STATE.matches.length);
  setText("sessionStatus", liveCourtCount ? `${liveCourtCount} court${liveCourtCount === 1 ? "" : "s"} live` : "Open play");
  renderBroadcastTicker(waitingCount, liveCourtCount, allPlayers);

  // 1. Render Waiting Queue
  const waiting = allPlayers
    .filter((p) => p.status === "WAITING" || p.status === "PAUSED")
    .sort((a, b) => (a.status === "PAUSED") - (b.status === "PAUSED") || a.games_played - b.games_played || a.last_played_at - b.last_played_at);

  document.getElementById("waitCount").textContent = waiting.filter((p) => p.status === "WAITING").length;
  document.getElementById("pendingCount").textContent = pending.length;
  document.getElementById("pendingList").innerHTML = pending.length
    ? pending.map((player) => `
      <div class="queue-item">
        <div class="queue-avatar">${escapeHtml(player.name).split(" ").map((part) => part[0]).join("").slice(0, 2).toUpperCase()}</div>
        <div>
          <strong class="queue-name">${escapeHtml(player.name)}</strong>
          <div class="player-meta">Waiting for host approval${lockInRequest(player) ? ` • ${lockInRequest(player)}` : ""}</div>
        </div>
        <div class="queue-actions">
          <button type="button" class="btn btn-lime btn-sm" data-action="approve-player" data-player-id="${player.id}">Approve</button>
          <button type="button" class="btn btn-danger btn-sm" data-action="delete-player" data-player-id="${player.id}">Decline</button>
        </div>
      </div>
    `).join("")
    : `<div class="empty-queue">No players awaiting approval.</div>`;
  document.getElementById("pendingApprovalCard").classList.toggle("has-pending", pending.length > 0);
  document.getElementById("waitingList").innerHTML = waiting.map((p, i) => `
    <div class="queue-item ${p.status === "PAUSED" ? "paused" : ""}">
      <div class="queue-avatar">${escapeHtml(p.name).split(" ").map((part) => part[0]).join("").slice(0, 2).toUpperCase()}</div>
      <div>
        <strong class="queue-name">#${i + 1} ${escapeHtml(p.name)}</strong>
        <div class="player-meta">Games: ${p.games_played} • W-L: ${p.wins}-${p.losses}</div>
        ${lockInRequest(p) ? `<div class="player-meta">${lockInRequest(p)}</div>` : ""}
      </div>
      <div>
        <button type="button" class="btn btn-dark btn-sm" data-action="toggle-pause" data-player-id="${p.id}">${p.status === "PAUSED" ? "Resume" : "Pause"}</button>
        <button type="button" class="btn btn-danger btn-sm" data-action="delete-player" data-player-id="${p.id}">✕</button>
      </div>
    </div>
  `).join("");

  // 2. Render Courts
  document.getElementById("courtsContainer").innerHTML = STATE.courts.map((c) => {
    if (c.status === "EMPTY") {
      return `
        <div class="court-card empty">
          <strong>${c.name} • OPEN</strong>
          <button type="button" class="btn btn-lime host-only" data-action="auto-stage" data-court-id="${c.id}">⚡ Auto-Assign Next 4</button>
        </div>
      `;
    }

    const isStaged = c.status === "STAGED";
    const badge = isStaged
      ? `<span class="badge badge-staged">UP NEXT</span>`
      : `<span class="badge badge-live" data-timer="${c.started_at}">LIVE</span>`;

    return `
      <div class="court-card ${isStaged ? "staged" : "live"}">
        <div class="court-top">
          <strong>${c.name}</strong>
          ${badge}
        </div>

        <div class="matchup">
          <div class="team-box">
            <span class="team-label-a">Team A</span>
            ${isStaged ? renderStagedTeam(c.team_a, c.id) : c.team_a.map(pLabel).join("<br>")}
          </div>
          <div class="vs-tag">VS</div>
          <div class="team-box">
            <span class="team-label-b">Team B</span>
            ${isStaged ? renderStagedTeam(c.team_b, c.id) : c.team_b.map(pLabel).join("<br>")}
          </div>
        </div>

        <div class="court-actions host-only">
          ${isStaged ? `
            <button type="button" class="btn btn-dark btn-sm" data-action="clear-court" data-court-id="${c.id}">Clear</button>
            <button type="button" class="btn btn-dark btn-sm" data-action="edit-teams" data-court-id="${c.id}">Edit Teams</button>
            <button type="button" class="btn btn-dark btn-sm" data-action="auto-stage" data-court-id="${c.id}">🎲 Re-Roll</button>
            <button type="button" class="btn btn-lime btn-sm" data-action="start-match" data-court-id="${c.id}">▶ Start & Call</button>
          ` : `
            <button class="btn btn-dark btn-sm" onclick='announceCourt("${c.name}", ${JSON.stringify(c.team_a)}, ${JSON.stringify(c.team_b)})'>🔊 Announce</button>
            <button class="btn btn-sky btn-sm" onclick="openScoreModal(${c.id})">🏁 Enter Score</button>
          `}
        </div>
      </div>
    `;
  }).join("");

  // 3. Render Leaderboard
  const ranked = [...allPlayers].sort((a, b) => b.wins - a.wins || b.point_diff - a.point_diff);
  document.getElementById("leaderboardBody").innerHTML = ranked.slice(0, 10).map((p) => `
    <tr>
      <td>${escapeHtml(p.name)} ${p.streak >= 2 ? `🔥${p.streak}` : ""}</td>
      <td class="center">${p.games_played}</td>
      <td class="center">${p.wins}-${p.losses}</td>
      <td class="right ${p.point_diff >= 0 ? "pos" : "neg"}">${p.point_diff >= 0 ? "+" : ""}${p.point_diff}</td>
    </tr>
  `).join("");

  // 4. Render Match History
  document.getElementById("historyList").innerHTML = STATE.matches.map((m) => `
    <div class="history-row">
      <span>${m.team_a.map(pName).join(" & ")}</span>
      <span class="score-pill">${m.score_a} - ${m.score_b}</span>
      <span>${m.team_b.map(pName).join(" & ")}</span>
    </div>
  `).join("") || `<span class="hint">No completed matches yet.</span>`;
}

// Live Match Timer
setInterval(() => {
  document.querySelectorAll("[data-timer]").forEach((el) => {
    const start = parseFloat(el.getAttribute("data-timer"));
    const sec = Math.max(0, Math.floor(Date.now() / 1000 - start));
    const m = String(Math.floor(sec / 60)).padStart(2, "0");
    const s = String(sec % 60).padStart(2, "0");
    el.textContent = `LIVE • ${m}:${s}`;
  });
}, 1000);

// User Actions
async function addPlayer(e) {
  e.preventDefault();
  const name = document.getElementById("playerName").value;
  await api("/api/players", "POST", { name });
  document.getElementById("playerName").value = "";
  refresh();
}

async function seedDemo() { await api("/api/players/demo", "POST"); refresh(); }
async function togglePause(pid) {
  try {
    await api(`/api/players/${encodeURIComponent(pid)}/toggle-pause`, "POST");
    await refresh();
  } catch (error) {
    alert(error.message);
  }
}
async function deletePlayer(pid) {
  try {
    await api(`/api/players/${encodeURIComponent(pid)}`, "DELETE");
    await refresh();
  } catch (error) {
    alert(error.message);
  }
}

async function approvePlayer(pid) {
  try {
    await api(`/api/players/${encodeURIComponent(pid)}/approve`, "POST");
    await refresh();
  } catch (error) {
    alert(error.message);
  }
}

async function updateSettings() {
  await api("/api/settings", "POST", {
    mode: document.getElementById("modeSelect").value,
    court_count: document.getElementById("courtCountSelect").value,
  });
  refresh();
}

async function saveGameInfo(event) {
  event.preventDefault();
  const status = document.getElementById("gameInfoStatus");
  status.textContent = "Saving game details...";
  status.className = "game-info-status";
  try {
    await api("/api/settings", "POST", {
      game_title: document.getElementById("gameTitle").value,
      game_date: document.getElementById("gameDate").value,
      game_start_time: document.getElementById("gameStartTime").value,
      game_end_time: document.getElementById("gameEndTime").value,
      game_location: document.getElementById("gameLocation").value,
      game_details: document.getElementById("gameDetails").value,
    });
    GAME_INFO_DIRTY = false;
    GAME_INFO_EDITING = false;
    setGameInfoLocked(true);
    await refresh();
    status.textContent = "Saved. Players will see the updated details.";
    status.className = "game-info-status success";
  } catch (error) {
    status.textContent = error.message;
    status.className = "game-info-status error";
  }
}

async function autoStage(cid) {
  try {
    await api(`/api/courts/${encodeURIComponent(cid)}/auto-stage`, "POST");
    await refresh();
  } catch (error) {
    alert(error.message);
  }
}
async function clearCourt(cid) {
  try {
    await api(`/api/courts/${encodeURIComponent(cid)}/clear`, "POST");
    await refresh();
  } catch (error) {
    alert(error.message);
  }
}

async function startMatch(cid) {
  const c = STATE.courts.find((x) => x.id === cid);
  await api(`/api/courts/${cid}/start`, "POST");
  announceCourt(c.name, c.team_a, c.team_b);
  refresh();
}

function openScoreModal(cid) {
  MODAL_COURT_ID = cid;
  const c = STATE.courts.find((x) => x.id === cid);
  document.getElementById("modalTitle").textContent = `Final Score • ${c.name}`;
  document.getElementById("modalTeamA").textContent = c.team_a.map(pName).join(" & ");
  document.getElementById("modalTeamB").textContent = c.team_b.map(pName).join(" & ");
  document.getElementById("scoreModal").classList.remove("hidden");
}

function closeScoreModal() { document.getElementById("scoreModal").classList.add("hidden"); }

function openEditTeams(courtId) {
  const court = STATE.courts.find((item) => item.id === courtId);
  if (!court || court.status !== "STAGED") return;
  EDIT_COURT_ID = courtId;
  document.getElementById("editTeamsTitle").textContent = `Edit Teams • ${court.name}`;
  const currentIds = [...court.team_a, ...court.team_b];
  const eligible = Object.values(STATE.players).filter((player) =>
    player.status === "WAITING" || currentIds.includes(player.id)
  );
  const selectIds = ["teamAPlayer1", "teamAPlayer2", "teamBPlayer1", "teamBPlayer2"];
  const selectedIds = [...court.team_a, ...court.team_b];

  selectIds.forEach((selectId, index) => {
    const select = document.getElementById(selectId);
    select.innerHTML = eligible.map((player) => {
      const paused = player.status === "PAUSED" ? " (Paused)" : "";
      return `<option value="${player.id}">${escapeHtml(player.name)}${paused}</option>`;
    }).join("");
    select.value = selectedIds[index] || "";
  });
  document.getElementById("editTeamsModal").classList.remove("hidden");
}

function closeEditTeams() {
  document.getElementById("editTeamsModal").classList.add("hidden");
  EDIT_COURT_ID = null;
}

async function saveEditedTeams(event) {
  event.preventDefault();
  const teamA = [
    document.getElementById("teamAPlayer1").value,
    document.getElementById("teamAPlayer2").value,
  ];
  const teamB = [
    document.getElementById("teamBPlayer1").value,
    document.getElementById("teamBPlayer2").value,
  ];
  if (new Set([...teamA, ...teamB]).size !== 4) {
    alert("Select four different players.");
    return;
  }
  try {
    await api(`/api/courts/${EDIT_COURT_ID}/teams`, "POST", {
      team_a: teamA,
      team_b: teamB,
    });
    closeEditTeams();
    await refresh();
  } catch (error) {
    alert(error.message);
  }
}

async function openCheckinQR() {
  const modal = document.getElementById("checkinQRModal");
  const image = document.getElementById("checkinQRImage");
  const link = document.getElementById("checkinQRLink");
  try {
    const info = await api("/api/checkin/info");
    image.src = `/api/checkin/qr?v=${Date.now()}`;
    link.href = info.join_url;
    link.textContent = info.join_url;
    modal.classList.remove("hidden");
  } catch (error) {
    alert(error.message);
  }
}

async function openPaymentQR() {
  try {
    await renderPaymentOptions();
    document.getElementById("paymentQRModal").classList.remove("hidden");
  } catch (error) {
    alert(error.message);
  }
}

function closePaymentQR() {
  document.getElementById("paymentQRModal").classList.add("hidden");
}

async function renderPaymentOptions() {
  const container = document.getElementById("paymentMethodList");
  const data = await api("/api/payment/options");
  const alternatives = data.methods.filter((method) => method.uploaded || method.enabled);
  const selectedMethod = data.methods.find((method) => method.id === data.primary_method);
  const primary = data.methods.find((method) => method.id === data.primary_method && method.uploaded);
  const cashIsPrimary = selectedMethod?.id === "cash";
  const preview = document.getElementById("primaryPaymentPreview");
  const previewImage = document.getElementById("primaryPaymentPreviewImage");
  const previewName = document.getElementById("primaryPaymentPreviewName");
  if (primary) {
    preview.classList.add("has-qr");
    previewImage.src = `${primary.qr_url}?v=${Date.now()}`;
    previewImage.style.display = "block";
    previewName.textContent = primary.name;
  } else {
    preview.classList.remove("has-qr");
    previewImage.removeAttribute("src");
    previewImage.style.display = "none";
    previewName.textContent = cashIsPrimary ? "Cash • Pay in person" : "No payment QR";
  }
  preview.classList.toggle("cash-payment", cashIsPrimary);
  container.innerHTML = `
    <label class="payment-primary-control">
      <span>Main payment</span>
      <select id="primaryPaymentSelect">
        <option value="">No payment QR</option>
        ${alternatives.map((method) => `
          <option value="${method.id}" ${method.id === data.primary_method ? "selected" : ""}>${escapeHtml(method.name)}</option>
        `).join("")}
      </select>
    </label>
    <label class="payment-upload compact-upload ${cashIsPrimary ? "hidden" : ""}">
      Upload QR
      <input type="file" accept="image/*" id="primaryPaymentUpload">
    </label>
    ${cashIsPrimary ? '<p class="payment-cash-note">No QR upload is needed for cash.</p>' : ""}
    <details class="payment-shortcuts">
      <summary>Other payment options</summary>
      <div class="payment-shortcut-list">
        ${data.methods.map((method) => `
          <div class="payment-shortcut">
            <label>
              <input type="checkbox" data-payment-enabled="${method.id}" ${method.enabled ? "checked" : ""}>
              <span>${escapeHtml(method.name)}</span>
            </label>
            ${method.id === "cash"
              ? '<span class="payment-no-qr">No QR needed</span>'
              : `<label class="payment-upload mini-upload">
                  ${method.uploaded ? "Replace" : "Upload"}
                  <input type="file" accept="image/*" data-payment-upload="${method.id}">
                </label>`}
          </div>
        `).join("")}
      </div>
    </details>
  `;

  document.getElementById("primaryPaymentSelect").addEventListener("change", async (event) => {
    const methods = [...document.querySelectorAll("[data-payment-enabled]:checked")]
      .map((checkbox) => checkbox.dataset.paymentEnabled);
    if (event.target.value && !methods.includes(event.target.value)) methods.push(event.target.value);
    await api("/api/payment/options", "POST", {
      methods,
      primary_method: event.target.value,
    });
    await renderPaymentOptions();
  });

  document.getElementById("primaryPaymentUpload").addEventListener("change", async (event) => {
    const methodId = document.getElementById("primaryPaymentSelect").value;
    if (!methodId) {
      alert("Choose a payment method first.");
      event.target.value = "";
      return;
    }
    await uploadPaymentOptionFor(methodId, event.target.files[0]);
  });

  container.querySelectorAll("[data-payment-enabled]").forEach((checkbox) => {
    checkbox.addEventListener("change", savePaymentOptions);
  });
  container.querySelectorAll("[data-payment-upload]").forEach((input) => {
    input.addEventListener("change", uploadPaymentOption);
  });
}

async function savePaymentOptions() {
  const enabled = [...document.querySelectorAll("[data-payment-enabled]:checked")]
    .map((checkbox) => checkbox.dataset.paymentEnabled);
  const primary = document.getElementById("primaryPaymentSelect")?.value || null;
  await api("/api/payment/options", "POST", {
    methods: enabled,
    primary_method: primary,
  });
  await renderPaymentOptions();
}

async function uploadPaymentOptionFor(methodId, file) {
  if (!file) return;
  const formData = new FormData();
  formData.append("qr", file);
  try {
    const response = await fetch(`/api/payment/qr/${encodeURIComponent(methodId)}`, {
      method: "POST",
      body: formData,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Payment QR upload failed.");
    const enabled = [...document.querySelectorAll("[data-payment-enabled]:checked")]
      .map((checkbox) => checkbox.dataset.paymentEnabled);
    if (!enabled.includes(methodId)) enabled.push(methodId);
    await api("/api/payment/options", "POST", {
      methods: enabled,
      primary_method: methodId,
    });
    await renderPaymentOptions();
  } catch (error) {
    alert(error.message);
  }
}

async function uploadPaymentOption(event) {
  const input = event.target;
  const methodId = input.dataset.paymentUpload;
  const file = input.files[0];
  if (!file) return;
  const formData = new FormData();
  formData.append("qr", file);
  try {
    const response = await fetch(`/api/payment/qr/${encodeURIComponent(methodId)}`, {
      method: "POST",
      body: formData,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Payment QR upload failed.");
    await renderPaymentOptions();
  } catch (error) {
    alert(error.message);
  }
}

function closeCheckinQR() {
  document.getElementById("checkinQRModal").classList.add("hidden");
}


async function submitScore() {
  await api("/api/matches/complete", "POST", {
    court_id: MODAL_COURT_ID,
    score_a: document.getElementById("scoreA").value,
    score_b: document.getElementById("scoreB").value,
  });
  closeScoreModal();
  refresh();
}

function setupActionHandlers() {
  const waitingList = document.getElementById("waitingList");
  const pendingList = document.getElementById("pendingList");
  const courtsContainer = document.getElementById("courtsContainer");

  waitingList?.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const action = button.dataset.action;
    const playerId = button.dataset.playerId;
    if (!action || !playerId) return;

    button.disabled = true;
    try {
      if (action === "toggle-pause") {
        await togglePause(playerId);
      } else if (action === "delete-player") {
        await deletePlayer(playerId);
      }
    } finally {
      button.disabled = false;
    }
  });

  pendingList?.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const playerId = button.dataset.playerId;
    if (!playerId) return;

    button.disabled = true;
    try {
      if (button.dataset.action === "approve-player") {
        await approvePlayer(playerId);
      } else if (button.dataset.action === "delete-player") {
        await deletePlayer(playerId);
      }
    } finally {
      button.disabled = false;
    }
  });

  courtsContainer?.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const action = button.dataset.action;
    const courtId = button.dataset.courtId;
    const playerId = button.dataset.playerId;
    if (!action) return;

    button.disabled = true;
    try {
      if (action === "toggle-pause" && playerId) {
        await togglePause(playerId);
      } else if (!courtId) {
        return;
      } else if (action === "auto-stage") {
        await autoStage(Number(courtId));
      } else if (action === "clear-court") {
        await clearCourt(Number(courtId));
      } else if (action === "edit-teams") {
        openEditTeams(Number(courtId));
      } else if (action === "start-match") {
        await startMatch(Number(courtId));
      }
    } finally {
      button.disabled = false;
    }
  });
}

async function resetSession() {
  if (confirm("End this session and archive its players, payments, and scores?")) {
    await api("/api/reset", "POST");
    refresh();
  }
}

function toggleTV() {
  document.body.classList.toggle("tv-mode");
  const isTV = document.body.classList.contains("tv-mode");
  document.getElementById("tvBtn").textContent = isTV ? "🛠 Host View" : "📺 TV View";
}

refresh();
setupActionHandlers();
document.getElementById("editTeamsForm").addEventListener("submit", saveEditedTeams);
const gameInfoForm = document.getElementById("gameInfoForm");
gameInfoForm.addEventListener("input", () => {
  GAME_INFO_DIRTY = true;
  const status = document.getElementById("gameInfoStatus");
  status.textContent = "";
  status.className = "game-info-status";
});
gameInfoForm.addEventListener("submit", saveGameInfo);
setInterval(refresh, 3000);

setInterval(() => {
  setText("liveClock", new Date().toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  }));
}, 1000);