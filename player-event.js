function renderPlayerEventDetails(event) {
  const panel = document.getElementById("playerEventDetails");
  if (!panel) return;

  const title = String(event?.game_title || "").trim();
  const gameDate = String(event?.game_date || "").trim();
  const startTime = String(event?.game_start_time || "").trim();
  const endTime = String(event?.game_end_time || "").trim();
  const location = String(event?.game_location || "").trim();
  const details = String(event?.game_details || "").trim();
  if (!title && !gameDate && !startTime && !endTime && !location && !details) {
    panel.classList.add("hidden");
    return;
  }

  document.getElementById("playerEventTitle").textContent = title;
  const date = gameDate ? new Date(`${gameDate}T00:00`) : null;
  const formattedDate = date && !Number.isNaN(date.getTime())
    ? date.toLocaleDateString([], {dateStyle: "medium"})
    : gameDate;
  const formatTime = (value) => {
    const time = new Date(`1970-01-01T${value}`);
    return Number.isNaN(time.getTime())
      ? value
      : time.toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
  };
  const formattedRange = startTime && endTime
    ? `${formatTime(startTime)} – ${formatTime(endTime)}`
    : startTime
      ? `Starts ${formatTime(startTime)}`
      : endTime
        ? `Ends ${formatTime(endTime)}`
        : "";
  const when = [formattedDate, formattedRange].filter(Boolean).join(" · ");
  const whenRow = document.getElementById("playerEventWhenRow");
  whenRow.classList.toggle("hidden", !when);
  document.getElementById("playerEventWhen").textContent = when;

  const whereRow = document.getElementById("playerEventWhereRow");
  whereRow.classList.toggle("hidden", !location);
  document.getElementById("playerEventWhere").textContent = location;

  const description = document.getElementById("playerEventDescription");
  description.textContent = details;
  description.classList.toggle("hidden", !details);
  panel.classList.remove("hidden");
}
