let PLAYER_STATE = null;
let PLAYER_FILTER = "ALL";

function escapePlayerHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function setPlayerAdminStatus(message, isError = false) {
  const status = document.getElementById("playerAdminStatus");
  status.textContent = message;
  status.classList.toggle("error", isError);
}

async function loadPlayerState() {
  const response = await fetch("/api/state");
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Could not load players.");
  PLAYER_STATE = data;
  renderPlayerRows();
}

function getLockedPartner(player, players) {
  if (player.locked_partner_id && players[player.locked_partner_id]) {
    return players[player.locked_partner_id];
  }
  return Object.values(players).find((candidate) =>
    candidate.locked_partner_id === player.id
  ) || null;
}

function renderPlayerRows() {
  const players = PLAYER_STATE.players;
  const playerList = Object.values(players).sort((a, b) =>
    a.name.localeCompare(b.name, undefined, { sensitivity: "base" })
  );
  const paidCount = playerList.filter((player) => player.payment_status !== "UNPAID").length;
  const unpaidCount = playerList.length - paidCount;
  const fee = Number(PLAYER_STATE.settings.session_fee) || 0;
  const collected = paidCount * fee;
  const lockedPairs = new Set();
  playerList.forEach((player) => {
    const partner = getLockedPartner(player, players);
    if (partner) lockedPairs.add([player.id, partner.id].sort().join(":"));
  });

  document.getElementById("playerTotal").textContent = playerList.length;
  document.getElementById("playerPaidTotal").textContent = paidCount;
  document.getElementById("playerUnpaidTotal").textContent = unpaidCount;
  document.getElementById("playerCollectedTotal").textContent =
    new Intl.NumberFormat(undefined, {style: "currency", currency: "PHP"}).format(collected);
  document.getElementById("partnerLockTotal").textContent = lockedPairs.size;
  const feeInput = document.getElementById("sessionFee");
  if (document.activeElement !== feeInput) feeInput.value = fee.toFixed(2);
  document.getElementById("playerFilter").value = PLAYER_FILTER;
  const visiblePlayers = playerList.filter((player) =>
    PLAYER_FILTER === "UNPAID"
      ? player.payment_status === "UNPAID"
      : PLAYER_FILTER === "PAID"
        ? player.payment_status !== "UNPAID"
        : true
  );

  document.getElementById("playerRows").innerHTML = visiblePlayers.length
    ? visiblePlayers.map((player) => {
      const partner = getLockedPartner(player, players);
      const canChangeLock = !["STAGED", "PLAYING"].includes(player.status)
        && (!partner || !["STAGED", "PLAYING"].includes(partner.status));
      const paymentStatus = ["UNPAID", "CASH", "ONLINE"].includes(player.payment_status)
        ? player.payment_status
        : "UNPAID";
      const partnerOptions = playerList
        .filter((candidate) => {
          if (candidate.id === player.id) return false;
          if (candidate.id === (partner && partner.id)) return true;
          if (!canChangeLock || partner) return false;
          if (["STAGED", "PLAYING"].includes(candidate.status)) return false;
          const hasOutboundLock = candidate.locked_partner_id
            && candidate.locked_partner_id !== player.id;
          const hasOtherIncomingLock = playerList.some((requester) =>
            requester.id !== player.id
            && requester.id !== candidate.id
            && requester.locked_partner_id === candidate.id
          );
          return !hasOutboundLock && !hasOtherIncomingLock;
        })
        .map((candidate) =>
          `<option value="${escapePlayerHtml(candidate.id)}">${escapePlayerHtml(candidate.name)}</option>`
        ).join("");

      return `
        <tr>
          <td>
            <strong class="player-record-name">${escapePlayerHtml(player.name)}</strong>
            <span class="player-record-meta">${escapePlayerHtml(player.id)}</span>
          </td>
          <td><span class="player-games-count">${Number(player.games_played) || 0}</span></td>
          <td><span class="player-status-badge ${escapePlayerHtml(player.status.toLowerCase())}">${escapePlayerHtml(player.status)}</span></td>
          <td>
            <select class="player-record-select" data-player-payment="${escapePlayerHtml(player.id)}" aria-label="Payment status for ${escapePlayerHtml(player.name)}">
              <option value="UNPAID" ${paymentStatus === "UNPAID" ? "selected" : ""}>Not paid</option>
              <option value="ONLINE" ${paymentStatus === "ONLINE" ? "selected" : ""}>Paid • Online</option>
              <option value="CASH" ${paymentStatus === "CASH" ? "selected" : ""}>Paid • Cash</option>
            </select>
          </td>
          <td>
            <select class="player-record-select" data-player-partner="${escapePlayerHtml(player.id)}" aria-label="Lock-in partner for ${escapePlayerHtml(player.name)}" ${canChangeLock ? "" : "disabled"}>
              <option value="">No partner lock</option>
              ${partnerOptions}
            </select>
            ${partner ? `<span class="player-record-meta">Always teamed with ${escapePlayerHtml(partner.name)}</span>` : ""}
          </td>
        </tr>
      `;
    }).join("")
    : `<tr><td colspan="5" class="players-loading">${
      playerList.length ? "No players match this filter." : "No players have checked in yet."
    }</td></tr>`;

  visiblePlayers.forEach((player) => {
    const partner = getLockedPartner(player, players);
    if (!partner) return;
    const select = [...document.querySelectorAll("[data-player-partner]")]
      .find((element) => element.dataset.playerPartner === player.id);
    if (select) select.value = partner.id;
  });
}

async function savePlayerChange(url, body, successMessage) {
  const response = await fetch(url, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Could not save player changes.");
  await loadPlayerState();
  setPlayerAdminStatus(successMessage);
}

document.getElementById("playerRows").addEventListener("change", async (event) => {
  const control = event.target;
  const playerId = control.dataset.playerPayment || control.dataset.playerPartner;
  if (!playerId) return;

  control.disabled = true;
  try {
    if (control.dataset.playerPayment) {
      await savePlayerChange(
        `/api/players/${encodeURIComponent(playerId)}/payment`,
        {payment_status: control.value},
        "Payment status saved."
      );
    } else {
      await savePlayerChange(
        `/api/players/${encodeURIComponent(playerId)}/lock-partner`,
        {partner_id: control.value || null},
        control.value ? "Partner lock-in saved." : "Partner lock-in removed."
      );
    }
  } catch (error) {
    setPlayerAdminStatus(error.message, true);
    await loadPlayerState();
  } finally {
    control.disabled = false;
  }
});

document.getElementById("playerFilter").addEventListener("change", (event) => {
  PLAYER_FILTER = event.target.value;
  renderPlayerRows();
});

document.getElementById("saveSessionFee").addEventListener("click", async () => {
  const input = document.getElementById("sessionFee");
  const fee = Number(input.value);
  if (!Number.isFinite(fee) || fee < 0 || fee > 1000000) {
    setPlayerAdminStatus("Enter a fee between ₱0 and ₱1,000,000.", true);
    return;
  }
  try {
    const response = await fetch("/api/settings", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({session_fee: fee}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not save session fee.");
    await loadPlayerState();
    setPlayerAdminStatus("Session fee saved.");
  } catch (error) {
    setPlayerAdminStatus(error.message, true);
  }
});

loadPlayerState().catch((error) => setPlayerAdminStatus(error.message, true));
setInterval(() => {
  loadPlayerState().catch((error) => setPlayerAdminStatus(error.message, true));
}, 5000);
