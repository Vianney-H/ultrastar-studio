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

function formatHumanDuration(ms) {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  if (m > 0) return `${m}m ${String(s).padStart(2, "0")}s`;
  return `${s}s`;
}

function formatJobTiming(job) {
  if (job.status === "queued") return "En attente dans la file";
  const startRaw = job.started_at || job.created_at;
  const startMs = Date.parse(startRaw);
  if (Number.isNaN(startMs)) return "";
  const isFinished = job.status === "ready" || job.status === "failed";
  const endMs = isFinished && job.updated_at ? Date.parse(job.updated_at) : Date.now();
  const elapsedMs = Math.max(0, endMs - startMs);
  const parts = [`Écoulé : ${formatHumanDuration(elapsedMs)}`];

  if (!isFinished) {
    if (job.progress >= 15 && job.progress < 100 && elapsedMs > 5000) {
      const etaMs = elapsedMs * ((100 - job.progress) / job.progress);
      parts.push(`Restant estimé : ~${formatHumanDuration(etaMs)}`);
    } else {
      parts.push("Restant estimé : calcul...");
    }
  }
  return parts.join(" • ");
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
  const dupEl = document.getElementById("search-duplicates");
  const usdbEl = document.getElementById("search-usdb");
  const resultsEl = document.getElementById("search-results");
  statusEl.textContent = "Recherche YouTube en cours...";
  dupEl.innerHTML = "";
  usdbEl.innerHTML = "";
  resultsEl.innerHTML = "";

  fetch(`/api/usdb/check?q=${encodeURIComponent(q)}`)
    .then((r) => (r.ok ? r.json() : null))
    .then((usdb) => {
      if (!usdb || !usdb.search_url) return;
      const matchesHtml =
        usdb.matches && usdb.matches.length
          ? ` — <strong>${usdb.matches.length} résultat(s) trouvé(s)</strong> : ` +
            usdb.matches
              .slice(0, 3)
              .map(
                (m) =>
                  `<a href="${escapeHtml(m.url)}" target="_blank" rel="noopener" style="color:var(--accent);">${escapeHtml(m.label)}</a>`
              )
              .join(", ")
          : "";
      usdbEl.innerHTML = `<div class="muted" style="margin-top:0.45rem;">USDB : <a href="${escapeHtml(usdb.search_url)}" target="_blank" rel="noopener" style="color:var(--accent);">Vérifier sur usdb.animux.de</a>${matchesHtml}</div>`;
    })
    .catch(() => {});

  const tokens = q
    .toLowerCase()
    .replace(/https?:\/\/\S+/g, "")
    .split(/[^a-z0-9àâäéèêëîïôöùûüç]+/i)
    .filter((t) => t.length >= 3);
  if (tokens.length && allLibrarySongs.length) {
    const matches = allLibrarySongs.filter((s) => {
      const hay = `${s.artist} ${s.title}`.toLowerCase();
      return tokens.every((t) => hay.includes(t));
    });
    if (matches.length) {
      const preview = matches
        .slice(0, 3)
        .map((m) => `${escapeHtml(m.artist)} — ${escapeHtml(m.title)}`)
        .join(", ");
      dupEl.innerHTML = `<div class="warn-box">Déjà dans ta bibliothèque (${matches.length}) : ${preview}${matches.length > 3 ? "…" : ""}</div>`;
    }
  }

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
  // Don't re-render if user is actively typing in a rename input or playing media
  const active = document.activeElement;
  if (active && active.closest("#staging-list") && active.tagName === "INPUT") {
    return;
  }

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
    const readyCount = jobs.filter((j) => j.status === "ready").length;
    if (readyCount >= 2) {
      const bar = document.createElement("div");
      bar.className = "card";
      bar.style.display = "flex";
      bar.style.justifyContent = "space-between";
      bar.style.alignItems = "center";
      bar.style.gap = "0.75rem";
      bar.style.flexWrap = "wrap";
      bar.innerHTML = `
        <span class="muted"><strong>${readyCount}</strong> chansons prêtes à être déplacées</span>
        <button class="success" type="button" id="promote-all-btn">Tout déplacer vers la bibliothèque (${readyCount})</button>
      `;
      bar.querySelector("#promote-all-btn").addEventListener("click", async () => {
        const r = await fetch("/api/jobs/promote-ready", { method: "POST" });
        if (r.ok) {
          await Promise.all([refreshStaging(), refreshLibrary(true)]);
        }
      });
      container.appendChild(bar);
    }
    jobs.forEach((job) => {
      const card = document.createElement("div");
      card.className = "card";
      const statusClass =
        job.status === "ready" ? "status-ready" : job.status === "failed" ? "status-failed" : "";
      const txtFile = job.files.find((f) => f.toLowerCase().endsWith(".txt"));
      const coverFile = job.files.find((f) => /\.(jpg|jpeg|png|webp)$/i.test(f));
      const audioFile = job.files.find((f) => /\.(mp3|ogg|wav|m4a|opus)$/i.test(f));
      const videoFile = job.files.find((f) => /\.(mp4|webm|mkv)$/i.test(f));
      const defaultTarget = job.artist ? `${job.artist} - ${job.title}` : job.title;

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
        <div class="muted" style="font-size:0.8rem; margin-top:0.2rem;">${escapeHtml(formatJobTiming(job))}</div>
        ${job.last_log_line ? `<div class="log-line" title="${escapeHtml(job.last_log_line)}">${escapeHtml(job.last_log_line)}</div>` : ""}
        ${job.error ? `<div class="status-failed" style="margin-top:0.5rem;">${escapeHtml(job.error)}</div>` : ""}
        ${
          job.status === "ready" && (audioFile || videoFile)
            ? `<div class="media-box">
                ${audioFile ? `<audio controls preload="none" src="/api/jobs/${job.id}/files/${encodePath(audioFile)}"></audio>` : ""}
                ${videoFile ? `<details style="margin-top:0.4rem;"><summary class="muted" style="cursor:pointer;">Aperçu vidéo</summary><video controls preload="none" style="margin-top:0.4rem;" src="/api/jobs/${job.id}/files/${encodePath(videoFile)}"></video></details>` : ""}
              </div>`
            : ""
        }
        ${
          job.status === "ready"
            ? `<div class="promote-row">
                <input type="text" data-role="target-name" value="${escapeHtml(defaultTarget)}" placeholder="Nom du dossier cible (Artiste - Titre)" />
                <button class="success" data-action="promote" type="button">Déplacer vers la bibliothèque</button>
              </div>`
            : ""
        }
        <div class="actions">
          ${job.status === "failed" ? `<button class="primary" data-action="retry" type="button">Relancer</button>` : ""}
          ${txtFile ? `<button class="secondary" data-action="preview-txt" type="button">Aperçu .txt</button>` : ""}
          ${job.files.includes("process.log") ? `<button class="secondary" data-action="preview-log" type="button">Voir log</button>` : ""}
          <button class="danger" data-action="delete" type="button">Supprimer</button>
        </div>
        <div class="preview-area"></div>
      `;

      const promoteBtn = card.querySelector('[data-action="promote"]');
      if (promoteBtn) {
        promoteBtn.addEventListener("click", async () => {
          const targetName = card.querySelector('[data-role="target-name"]').value.trim();
          const qs = targetName ? `?folder_name=${encodeURIComponent(targetName)}` : "";
          const r = await fetch(`/api/jobs/${job.id}/promote${qs}`, { method: "POST" });
          if (r.ok) {
            await Promise.all([refreshStaging(), refreshLibrary(true)]);
          }
        });
      }

      const retryBtn = card.querySelector('[data-action="retry"]');
      if (retryBtn) {
        retryBtn.addEventListener("click", async () => {
          await fetch(`/api/jobs/${job.id}/retry`, { method: "POST" });
          await refreshStaging();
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
    `${s.artist} ${s.title} ${s.language || ""} ${s.ai_generated ? "ia" : ""}`
      .toLowerCase()
      .includes(filter)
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

  const grid = document.createElement("div");
  grid.className = "lib-grid";

  slice.forEach((s) => {
    const coverUrl = s.cover_file
      ? `/api/library/${encodeURIComponent(s.folder_name)}/files/${encodePath(s.cover_file)}`
      : null;
    const coverHtml = coverUrl
      ? `<img class="song-cover" src="${coverUrl}" alt="" loading="lazy" />`
      : `<div class="song-cover">♪</div>`;

    const card = document.createElement("article");
    card.className = "song-card";
    card.title = s.folder_name;
    card.innerHTML = `
      ${coverHtml}
      <div class="song-body">
        <div class="song-title">${escapeHtml(s.title)}</div>
        <div class="song-artist">${escapeHtml(s.artist)}</div>
        <div class="song-meta">
          ${s.ai_generated ? `<span class="pill pill-ai">IA</span>` : ""}
          ${s.language ? `<span class="pill">${escapeHtml(s.language)}</span>` : ""}
          ${s.bpm ? `<span class="pill">${escapeHtml(s.bpm)} BPM</span>` : ""}
          ${s.video_file ? `<span class="pill">Vidéo</span>` : ""}
        </div>
      </div>
    `;
    card.addEventListener("click", () => openSongModal(s));
    grid.appendChild(card);
  });

  el.innerHTML = "";
  el.appendChild(grid);

  if (slice.length < filtered.length) {
    const wrap = document.createElement("div");
    wrap.className = "load-more-wrap";
    wrap.innerHTML = `<button id="load-more-btn" class="secondary" type="button">Afficher plus (${slice.length} / ${filtered.length})</button>`;
    wrap.querySelector("button").addEventListener("click", () => {
      visibleLimit += PAGE_SIZE;
      renderLibrary();
    });
    el.appendChild(wrap);
  }
}

async function openSongModal(song) {
  const modal = document.getElementById("song-modal");
  document.getElementById("modal-title").textContent = song.title;
  document.getElementById("modal-artist").textContent = song.artist;

  const coverUrl = song.cover_file
    ? `/api/library/${encodeURIComponent(song.folder_name)}/files/${encodePath(song.cover_file)}`
    : null;
  const audioUrl = song.audio_file
    ? `/api/library/${encodeURIComponent(song.folder_name)}/files/${encodePath(song.audio_file)}`
    : null;

  const body = document.getElementById("modal-body");
  body.innerHTML = `
    ${coverUrl ? `<img src="${coverUrl}" alt="" style="width:100%; max-height:240px; object-fit:cover; border-radius:8px; margin-bottom:0.75rem;" />` : ""}
    <div class="song-meta" style="margin-bottom:0.75rem;">
      ${song.ai_generated ? `<span class="pill pill-ai">Généré par IA</span>` : ""}
      ${song.language ? `<span class="pill">${escapeHtml(song.language)}</span>` : ""}
      ${song.bpm ? `<span class="pill">${escapeHtml(song.bpm)} BPM</span>` : ""}
      ${song.year ? `<span class="pill">${escapeHtml(song.year)}</span>` : ""}
      ${song.genre ? `<span class="pill">${escapeHtml(song.genre)}</span>` : ""}
      <span class="pill">${escapeHtml(song.folder_name)}</span>
    </div>
    ${audioUrl ? `<div class="media-box"><audio controls preload="none" src="${audioUrl}"></audio></div>` : ""}
    <form id="modal-edit-form" style="margin-top:0.85rem;">
      <div class="muted" style="font-weight:600;">Modifier les métadonnées (.txt)</div>
      <div class="edit-grid">
        <input id="edit-title" type="text" value="${escapeHtml(song.title)}" placeholder="Titre" required />
        <input id="edit-artist" type="text" value="${escapeHtml(song.artist)}" placeholder="Artiste" required />
        <input id="edit-language" type="text" value="${escapeHtml(song.language || "")}" placeholder="Langue" />
      </div>
      <div class="actions">
        <button class="primary" type="submit">Enregistrer</button>
        <button id="modal-delete-btn" class="danger" type="button">Supprimer de la bibliothèque</button>
      </div>
      <div id="modal-edit-status" class="muted" style="margin-top:0.4rem;"></div>
    </form>
    ${song.txt_file ? `<div id="modal-txt" style="margin-top:0.75rem;"><span class="muted">Chargement des paroles...</span></div>` : ""}
  `;
  modal.classList.remove("hidden");

  document.getElementById("modal-edit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const st = document.getElementById("modal-edit-status");
    st.textContent = "Enregistrement...";
    const r = await fetch(`/api/library/${encodeURIComponent(song.folder_name)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: document.getElementById("edit-title").value,
        artist: document.getElementById("edit-artist").value,
        language: document.getElementById("edit-language").value,
      }),
    });
    if (r.ok) {
      st.textContent = "Enregistré.";
      await refreshLibrary(true);
    } else {
      st.textContent = "Erreur lors de la sauvegarde.";
    }
  });

  document.getElementById("modal-delete-btn").addEventListener("click", async () => {
    if (!confirm(`Supprimer définitivement « ${song.artist} - ${song.title} » ?`)) return;
    const r = await fetch(`/api/library/${encodeURIComponent(song.folder_name)}`, {
      method: "DELETE",
    });
    if (r.ok) {
      document.getElementById("modal-close").click();
      await refreshLibrary(true);
    }
  });

  if (song.txt_file) {
    try {
      const res = await fetch(
        `/api/library/${encodeURIComponent(song.folder_name)}/files/${encodePath(song.txt_file)}`
      );
      const txt = await res.text();
      document.getElementById("modal-txt").innerHTML = `<pre>${escapeHtml(txt.slice(0, 8000))}</pre>`;
    } catch {
      document.getElementById("modal-txt").innerHTML = "";
    }
  }
}

document.getElementById("modal-close").addEventListener("click", () => {
  document.getElementById("song-modal").classList.add("hidden");
  document.getElementById("modal-body").innerHTML = "";
});
document.getElementById("song-modal").addEventListener("click", (e) => {
  if (e.target.id === "song-modal") {
    document.getElementById("modal-close").click();
  }
});

document.getElementById("library-filter").addEventListener("input", () => {
  visibleLimit = PAGE_SIZE;
  renderLibrary();
});
document.getElementById("refresh-library").addEventListener("click", () => refreshLibrary(true));

loadHealth();
refreshStaging();
refreshLibrary(false);
setInterval(refreshStaging, 3000);

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
