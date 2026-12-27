const tabs = document.querySelectorAll(".tab-btn");
const panels = document.querySelectorAll(".tab-panel");
const PAGE_SIZE = 48;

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

function encodePath(relPath) {
  return relPath.split("/").map(encodeURIComponent).join("/");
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
  try {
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
      const coverFile = job.files.find((f) => /\.(jpg|jpeg|png|webp)$/i.test(f));

      const thumbHtml = coverFile
        ? `<img class="mini-thumb" src="/api/jobs/${job.id}/files/${encodePath(coverFile)}" alt="" loading="lazy" />`
        : `<div class="mini-thumb">♪</div>`;

      card.innerHTML = `
        <div class="staging-head">
          <div class="staging-left">
            ${thumbHtml}
            <div style="min-width:0;">
              <strong style="word-break:break-word;">${escapeHtml(job.title)}</strong>
              <div class="muted" style="word-break:break-all;">Dossier : <code>${escapeHtml(job.folder_name)}</code></div>
            </div>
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
            await Promise.all([refreshStaging(), refreshLibrary(true)]);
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
  } catch {
    // Keep UI resilient during transient network hiccups
  }
}

async function toggleFilePreview(card, jobId, filePath) {
  const area = card.querySelector(".preview-area");
  if (area.dataset.open === filePath) {
    area.innerHTML = "";
    area.dataset.open = "";
    return;
  }
  const res = await fetch(`/api/jobs/${jobId}/files/${encodePath(filePath)}`);
  const text = await res.text();
  area.innerHTML = `<pre>${escapeHtml(text.slice(0, 8000))}</pre>`;
  area.dataset.open = filePath;
}

let allLibrarySongs = [];
let visibleLimit = PAGE_SIZE;

async function refreshLibrary(force = false) {
  const statusEl = document.getElementById("library-status");
  statusEl.textContent = "Chargement de la bibliothèque...";
  try {
    const res = await fetch(force ? "/api/library?refresh=true" : "/api/library");
    allLibrarySongs = await res.json();
    document.getElementById("library-count").textContent = allLibrarySongs.length;
    visibleLimit = PAGE_SIZE;
    renderLibrary();
  } catch (err) {
    statusEl.textContent = `Erreur de chargement : ${err.message}`;
  }
}

function renderLibrary() {
  const filter = document.getElementById("library-filter").value.trim().toLowerCase();
  const filtered = allLibrarySongs.filter((s) =>
    `${s.artist} ${s.title} ${s.language || ""}`.toLowerCase().includes(filter)
  );
  const statusEl = document.getElementById("library-status");
  const el = document.getElementById("library-list");

  if (!filtered.length) {
    statusEl.textContent = "0 chanson trouvée.";
    el.innerHTML = `<div class="muted" style="margin-top:0.5rem;">Aucune chanson dans la bibliothèque.</div>`;
    return;
  }

  const slice = filtered.slice(0, visibleLimit);
  statusEl.textContent = `Affichage de ${slice.length} sur ${filtered.length} chanson(s).`;

  const cards = slice
    .map((s) => {
      const coverUrl = s.cover_file
        ? `/api/library/${encodeURIComponent(s.folder_name)}/files/${encodePath(s.cover_file)}`
        : null;
      const coverHtml = coverUrl
        ? `<img class="song-cover" src="${coverUrl}" alt="" loading="lazy" />`
        : `<div class="song-cover">♪</div>`;
      return `
        <article class="song-card" title="${escapeHtml(s.folder_name)}">
          ${coverHtml}
          <div class="song-body">
            <div class="song-title">${escapeHtml(s.title)}</div>
            <div class="song-artist">${escapeHtml(s.artist)}</div>
            <div class="song-meta">
              ${s.language ? `<span class="pill">${escapeHtml(s.language)}</span>` : ""}
              ${s.bpm ? `<span class="pill">${escapeHtml(s.bpm)} BPM</span>` : ""}
              ${s.video_file ? `<span class="pill">Vidéo</span>` : ""}
            </div>
          </div>
        </article>`;
    })
    .join("");

  const hasMore = slice.length < filtered.length;
  el.innerHTML = `
    <div class="lib-grid">${cards}</div>
    ${hasMore ? `<div class="load-more-wrap"><button id="load-more-btn" class="secondary" type="button">Afficher plus (${slice.length} / ${filtered.length})</button></div>` : ""}
  `;

  const moreBtn = document.getElementById("load-more-btn");
  if (moreBtn) {
    moreBtn.addEventListener("click", () => {
      visibleLimit += PAGE_SIZE;
      renderLibrary();
    });
  }
}

document.getElementById("library-filter").addEventListener("input", () => {
  visibleLimit = PAGE_SIZE;
  renderLibrary();
});
document.getElementById("refresh-library").addEventListener("click", () => refreshLibrary(true));

loadHealth();
refreshStaging();
refreshLibrary(false);
setInterval(refreshStaging, 3000);
