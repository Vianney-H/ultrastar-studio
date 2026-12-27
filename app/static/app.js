const tabs = document.querySelectorAll(".tab-btn");
const panels = document.querySelectorAll(".tab-panel");

tabs.forEach((btn) => {
  btn.addEventListener("click", () => {
    tabs.forEach((b) => b.classList.remove("active"));
    panels.forEach((p) => p.classList.add("hidden"));
    btn.classList.add("active");
    document.getElementById(`tab-${btn.dataset.tab}`).classList.remove("hidden");
  });
});

function formatDuration(seconds) {
  if (!seconds) return "—";
  const m = Math.floor(seconds / 60);
  const s = String(seconds % 60).padStart(2, "0");
  return `${m}:${s}`;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function loadHealth() {
  try {
    const res = await fetch("/api/health");
    const data = await res.json();
    document.getElementById("driver-badge").textContent = `driver: ${data.driver}`;
  } catch {
    document.getElementById("driver-badge").textContent = "hors ligne";
  }
}

document.getElementById("search-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = document.getElementById("search-input").value.trim();
  if (!q) return;
  const statusEl = document.getElementById("search-status");
  const resultsEl = document.getElementById("search-results");
  statusEl.textContent = "Recherche YouTube en cours...";
  resultsEl.innerHTML = "";

  try {
    const res = await fetch(`/api/search?q=${encodeURIComponent(q)}`);
    if (!res.ok) throw new Error(await res.text());
    const items = await res.json();
    statusEl.textContent = `${items.length} résultat(s) trouvé(s).`;

    items.forEach((item) => {
      const div = document.createElement("div");
      div.className = "yt-item";
      div.innerHTML = `
        ${item.thumbnail ? `<img src="${escapeHtml(item.thumbnail)}" alt="" />` : ""}
        <div class="yt-meta">
          <div class="yt-title">${escapeHtml(item.title)}</div>
          <div class="muted">${escapeHtml(item.channel || "Chaîne inconnue")} • ${formatDuration(item.duration_seconds)}</div>
        </div>
        <button class="primary" type="button">Générer</button>
      `;
      div.querySelector("button").addEventListener("click", () => createJob(q, item));
      resultsEl.appendChild(div);
    });
  } catch (err) {
    statusEl.textContent = `Erreur : ${err.message}`;
  }
});

async function createJob(query, item) {
  const res = await fetch("/api/jobs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      query,
      youtube_url: item.url,
      title: item.title,
      artist: item.channel,
    }),
  });
  if (res.ok) {
    await refreshStaging();
    document.querySelector('[data-tab="staging"]').click();
  }
}

async function refreshStaging() {
  const res = await fetch("/api/jobs");
  const jobs = await res.json();
  document.getElementById("staging-count").textContent = jobs.length;
  const container = document.getElementById("staging-list");

  if (!jobs.length) {
    container.innerHTML = `<div class="card muted">Aucune création en cours dans le dossier staging.</div>`;
    return;
  }

  container.innerHTML = "";
  jobs.forEach((job) => {
    const card = document.createElement("div");
    card.className = "card";
    const statusClass =
      job.status === "ready" ? "status-ready" : job.status === "failed" ? "status-failed" : "";
    const txtFile = job.files.find((f) => f.toLowerCase().endsWith(".txt"));

    card.innerHTML = `
      <div style="display:flex; justify-content:space-between; gap:1rem; flex-wrap:wrap;">
        <div>
          <strong>${escapeHtml(job.title)}</strong>
          <div class="muted">Dossier : <code>${escapeHtml(job.folder_name)}</code></div>
        </div>
        <span class="badge ${statusClass}">${escapeHtml(job.status)} (${job.progress}%)</span>
      </div>
      <div class="progress-bar"><div class="progress-fill" style="width:${job.progress}%"></div></div>
      <div class="muted">${escapeHtml(job.step_label)}</div>
      ${job.error ? `<div class="status-failed" style="margin-top:0.5rem;">${escapeHtml(job.error)}</div>` : ""}
      <div class="actions">
        ${job.status === "ready" ? `<button class="success" data-action="promote">Déplacer vers la bibliothèque</button>` : ""}
        ${txtFile ? `<button class="secondary" data-action="preview-txt">Aperçu .txt</button>` : ""}
        ${job.files.includes("process.log") ? `<button class="secondary" data-action="preview-log">Voir log</button>` : ""}
        <button class="danger" data-action="delete">Supprimer</button>
      </div>
      <div class="preview-area"></div>
    `;

    const promoteBtn = card.querySelector('[data-action="promote"]');
    if (promoteBtn) {
      promoteBtn.addEventListener("click", async () => {
        const r = await fetch(`/api/jobs/${job.id}/promote`, { method: "POST" });
        if (r.ok) {
          await Promise.all([refreshStaging(), refreshLibrary()]);
        }
      });
    }

    const txtBtn = card.querySelector('[data-action="preview-txt"]');
    if (txtBtn) {
      txtBtn.addEventListener("click", () => toggleFilePreview(card, job.id, txtFile));
    }

    const logBtn = card.querySelector('[data-action="preview-log"]');
    if (logBtn) {
      logBtn.addEventListener("click", () => toggleFilePreview(card, job.id, "process.log"));
    }

    card.querySelector('[data-action="delete"]').addEventListener("click", async () => {
      await fetch(`/api/jobs/${job.id}`, { method: "DELETE" });
      await refreshStaging();
    });

    container.appendChild(card);
  });
}

async function toggleFilePreview(card, jobId, filePath) {
  const area = card.querySelector(".preview-area");
  if (area.dataset.open === filePath) {
    area.innerHTML = "";
    area.dataset.open = "";
    return;
  }
  const res = await fetch(`/api/jobs/${jobId}/files/${encodeURIComponent(filePath)}`);
  const text = await res.text();
  area.innerHTML = `<pre>${escapeHtml(text.slice(0, 8000))}</pre>`;
  area.dataset.open = filePath;
}

let allLibrarySongs = [];

async function refreshLibrary() {
  const res = await fetch("/api/library");
  allLibrarySongs = await res.json();
  document.getElementById("library-count").textContent = allLibrarySongs.length;
  renderLibrary();
}

function renderLibrary() {
  const filter = document.getElementById("library-filter").value.trim().toLowerCase();
  const list = allLibrarySongs.filter((s) =>
    `${s.artist} ${s.title} ${s.language || ""}`.toLowerCase().includes(filter)
  );
  const el = document.getElementById("library-list");
  if (!list.length) {
    el.innerHTML = `<div class="muted">Aucune chanson dans la bibliothèque.</div>`;
    return;
  }

  const rows = list
    .map(
      (s) => `
      <tr>
        <td><strong>${escapeHtml(s.title)}</strong></td>
        <td>${escapeHtml(s.artist)}</td>
        <td>${escapeHtml(s.language || "—")}</td>
        <td>${escapeHtml(s.bpm || "—")}</td>
        <td><code>${escapeHtml(s.folder_name)}</code></td>
      </tr>`
    )
    .join("");

  el.innerHTML = `
    <table>
      <thead>
        <tr>
          <th>Titre</th>
          <th>Artiste</th>
          <th>Langue</th>
          <th>BPM</th>
          <th>Dossier</th>
        </tr>
      </thead>
      <tbody>${rows}</tbody>
    </table>
  `;
}

document.getElementById("library-filter").addEventListener("input", renderLibrary);
document.getElementById("refresh-library").addEventListener("click", refreshLibrary);

loadHealth();
refreshStaging();
refreshLibrary();
setInterval(refreshStaging, 3000);
