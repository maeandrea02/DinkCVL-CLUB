function escapeSessionHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatSessionDate(timestamp) {
  return timestamp ? new Date(timestamp * 1000).toLocaleString() : "Unknown date";
}

function formatSessionMoney(amount) {
  return new Intl.NumberFormat(undefined, {
    style: "currency",
    currency: "PHP",
    maximumFractionDigits: 2,
  }).format(Number(amount) || 0);
}

async function loadSessionArchives() {
  const response = await fetch("/api/sessions");
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Could not load session history.");
  const archives = data.sessions || [];
  document.getElementById("archiveCount").textContent =
    `${archives.length} archived session${archives.length === 1 ? "" : "s"}`;
  document.getElementById("sessionArchiveList").innerHTML = archives.length
    ? archives.map((archive) => `
      <button type="button" class="session-archive-item" data-session-id="${escapeSessionHtml(archive.id)}">
        <strong>${escapeSessionHtml(formatSessionDate(archive.ended_at))}</strong>
        <span>${archive.player_count} players • ${archive.match_count} games</span>
        <span>${formatSessionMoney(archive.amount_collected)} collected • ${archive.unpaid_count} unpaid</span>
      </button>
    `).join("")
    : `<div class="session-history-empty">No archived sessions yet. Reset a session to save its history.</div>`;
}

async function showSessionArchive(sessionId, button) {
  const response = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
  const archive = await response.json();
  if (!response.ok) throw new Error(archive.error || "Could not load this session.");

  document.querySelectorAll(".session-archive-item").forEach((item) =>
    item.classList.toggle("active", item === button)
  );
  const players = Object.fromEntries(archive.players.map((player) => [player.id, player]));
  const teamNames = (ids) => ids.map((id) =>
    escapeSessionHtml(players[id]?.name || "Unknown player")
  ).join(" & ");

  document.getElementById("sessionArchiveDetail").innerHTML = `
    <header class="session-detail-heading">
      <div>
        <span class="eyebrow">Archived session</span>
        <h2>${escapeSessionHtml(formatSessionDate(archive.ended_at))}</h2>
        <p>Started ${escapeSessionHtml(formatSessionDate(archive.started_at))}</p>
      </div>
      <button type="button" class="btn btn-sm btn-danger session-delete-button"
        data-delete-session-id="${escapeSessionHtml(archive.id)}">Delete history</button>
    </header>
    <div class="session-detail-summary">
      <article><span>Games</span><strong>${archive.match_count}</strong></article>
      <article><span>Fee per player</span><strong>${formatSessionMoney(archive.fee_per_player)}</strong></article>
      <article><span>Collected</span><strong>${formatSessionMoney(archive.amount_collected)}</strong></article>
      <article><span>Unpaid</span><strong>${archive.unpaid_count}</strong></article>
    </div>
    <h3>Final scores</h3>
    <div class="session-score-list">
      ${archive.matches.length ? archive.matches.map((match) => `
        <div class="session-score-row">
          <span>${teamNames(match.team_a)}</span>
          <strong>${match.score_a} - ${match.score_b}</strong>
          <span>${teamNames(match.team_b)}</span>
        </div>
      `).join("") : `<div class="session-history-empty">No completed games in this session.</div>`}
    </div>
    <h3>Players and payments</h3>
    <div class="session-player-list">
      ${archive.players.map((player) => `
        <div class="session-player-row">
          <span><strong>${escapeSessionHtml(player.name)}</strong><small>${player.games_played} games • ${player.wins}-${player.losses}</small></span>
          <span>${player.payment_status === "UNPAID" ? "Not paid" : `Paid • ${escapeSessionHtml(player.payment_status === "CASH" ? "Cash" : "Online")}`}</span>
        </div>
      `).join("") || `<div class="session-history-empty">No players in this session.</div>`}
    </div>
  `;
}

document.getElementById("sessionArchiveList").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-session-id]");
  if (!button) return;
  try {
    await showSessionArchive(button.dataset.sessionId, button);
    const status = document.getElementById("sessionHistoryStatus");
    status.textContent = "";
    status.classList.remove("error");
  } catch (error) {
    document.getElementById("sessionHistoryStatus").textContent = error.message;
    document.getElementById("sessionHistoryStatus").classList.add("error");
  }
});

document.getElementById("sessionArchiveDetail").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-delete-session-id]");
  if (!button) return;
  if (!window.confirm("Permanently delete this archived session? This cannot be undone.")) return;

  button.disabled = true;
  try {
    const response = await fetch(
      `/api/sessions/${encodeURIComponent(button.dataset.deleteSessionId)}`,
      { method: "DELETE" }
    );
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not delete this session.");

    document.getElementById("sessionArchiveDetail").innerHTML =
      `<div class="session-history-empty">Select an archived session to view its scores and payments.</div>`;
    await loadSessionArchives();
    const status = document.getElementById("sessionHistoryStatus");
    status.textContent = "Archived session deleted.";
    status.classList.remove("error");
  } catch (error) {
    button.disabled = false;
    const status = document.getElementById("sessionHistoryStatus");
    status.textContent = error.message;
    status.classList.add("error");
  }
});

loadSessionArchives().catch((error) => {
  document.getElementById("archiveCount").textContent = "History unavailable";
  document.getElementById("sessionHistoryStatus").textContent = error.message;
  document.getElementById("sessionHistoryStatus").classList.add("error");
});
