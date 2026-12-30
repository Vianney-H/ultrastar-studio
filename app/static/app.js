const { attachKaraokeVisualizer, parseUltrastarTxt, syncVideoWithAudio } = window.KaraokeUI || {};

const tabs = document.querySelectorAll(".tab-btn");
const panels = document.querySelectorAll(".tab-panel");
const PAGE_SIZE = 48;
const VALID_TABS = new Set(["import", "staging", "library"]);

const I18N = {
  fr: {
    importTab: "Importer",
    stagingTab: "En cours",
    libraryTab: "Bibliothèque",
    searchPlaceholder: "Artiste - titre ou URL YouTube...",
    searchBtn: "Rechercher",
    filterPlaceholder: "Filtrer (titre, artiste, langue, ia)...",
    refreshBtn: "Actualiser",
    anomaliesBtn: "Anomalies",
    closeBtn: "Fermer",
    saveBtn: "Enregistrer",
    testGotifyBtn: "Tester Gotify",
    gapLabel: "Recalage #GAP",
    issuesMap: {
      missing_txt: "Fichier .txt manquant",
      broken_mp3_ref: "Référence #MP3 introuvable",
      missing_audio: "Fichier audio manquant",
      broken_video_ref: "Référence #VIDEO introuvable",
      missing_cover: "Pochette manquante",
    },
  },
  en: {
    importTab: "Import",
    stagingTab: "Queue",
    libraryTab: "Library",
    searchPlaceholder: "Artist - title or YouTube URL...",
    searchBtn: "Search",
    filterPlaceholder: "Filter (title, artist, language, ia)...",
    refreshBtn: "Refresh",
    anomaliesBtn: "Issues",
    closeBtn: "Close",
    saveBtn: "Save",
    testGotifyBtn: "Test Gotify",
    gapLabel: "Shift #GAP",
    issuesMap: {
      missing_txt: "Missing .txt file",
      broken_mp3_ref: "Broken #MP3 reference",
      missing_audio: "Missing audio file",
      broken_video_ref: "Broken #VIDEO reference",
      missing_cover: "Missing cover image",
    },
  },
};

let currentLang =
  localStorage.getItem("ultrastar_lang") ||
  (navigator.language && navigator.language.toLowerCase().startsWith("fr") ? "fr" : "en");

function t(key) {
  return (I18N[currentLang] && I18N[currentLang][key]) || I18N.fr[key] || key;
}

function applyLanguage() {
  document.documentElement.lang = currentLang;
  document.getElementById("lang-btn").textContent = currentLang.toUpperCase();
  document.querySelector('[data-tab="import"] span').textContent = t("importTab");
  const stCount = document.getElementById("staging-count").textContent;
  document.querySelector('[data-tab="staging"] span').innerHTML = `${t("stagingTab")} <span class="nav-count">(<span id="staging-count">${stCount}</span>)</span>`;
  const libCount = document.getElementById("library-count").textContent;
  document.querySelector('[data-tab="library"] span').innerHTML = `${t("libraryTab")} <span class="nav-count">(<span id="library-count">${libCount}</span>)</span>`;
  document.getElementById("search-input").placeholder = t("searchPlaceholder");
  document.querySelector('#search-form button[type="submit"]').textContent = t("searchBtn");
  document.getElementById("library-filter").placeholder = t("filterPlaceholder");
  document.getElementById("refresh-library").textContent = t("refreshBtn");
  const issCount = document.getElementById("issues-count").textContent;
  document.getElementById("issues-filter-btn").innerHTML = `${t("anomaliesBtn")} (<span id="issues-count">${issCount}</span>)`;
  document.getElementById("job-modal-close").textContent = t("closeBtn");
  document.getElementById("modal-close").textContent = t("closeBtn");
  document.getElementById("settings-close").textContent = t("closeBtn");
  document.getElementById("test-gotify-btn").textContent = t("testGotifyBtn");
}

document.getElementById("lang-btn").addEventListener("click", () => {
  currentLang = currentLang === "fr" ? "en" : "fr";
  localStorage.setItem("ultrastar_lang", currentLang);
  applyLanguage();
});

function activateTab(tabName) {
  const target = VALID_TABS.has(tabName) ? tabName : "import";
  tabs.forEach((b) => b.classList.toggle("active", b.dataset.tab === target));
  panels.forEach((p) => p.classList.toggle("hidden", p.id !== `tab-${target}`));
  localStorage.setItem("ultrastar_tab", target);
  if (window.location.hash !== `#${target}`) {
    history.replaceState(null, "", `#${target}`);
  }
}

tabs.forEach((btn) => {
  btn.addEventListener("click", () => activateTab(btn.dataset.tab));
});

const initialHash = window.location.hash.replace("#", "");
const initialTab = VALID_TABS.has(initialHash)
  ? initialHash
  : localStorage.getItem("ultrastar_tab") || "import";
activateTab(initialTab);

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

/* --- New Import / Search --- */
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

  const cleanQuery = q.replace(/https?:\/\/\S+/g, "").trim();
  if (cleanQuery.length >= 3) {
    fetch(`/api/library/page?q=${encodeURIComponent(cleanQuery)}&limit=3`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (data && data.total > 0) {
          const preview = data.items
            .map((m) => `${escapeHtml(m.artist)} — ${escapeHtml(m.title)}`)
            .join(", ");
          dupEl.innerHTML = `<div class="warn-box">Déjà dans ta bibliothèque (${data.total}) : ${preview}${data.total > 3 ? "…" : ""}</div>`;
        }
      })
      .catch(() => {});
  }

  fetch(`/api/usdb/check?q=${encodeURIComponent(q)}`)
    .then((r) => (r.ok ? r.json() : null))
    .then((usdb) => {
      if (!usdb || !usdb.search_url) return;
      const matchesHtml =
        usdb.matches && usdb.matches.length
          ? ` — <strong>${usdb.matches.length} résultat(s)</strong> : ` +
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
          ${item.in_library ? `<div class="song-meta"><span class="pill" style="color:#fde68a; border-color:rgba(245,158,11,0.5);">Déjà dans la bibliothèque</span></div>` : ""}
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
    activateTab("staging");
  }
}

/* --- Synthetic Staging List + Detail Modal --- */
let latestJobs = [];
let openJobId = null;

function renderJobBadges(job) {
  const pills = [];
  if (job.source_library_folder) {
    pills.push(`<span class="pill">${job.disable_separation ? "Régén. locale • Sans Demucs" : "Régénération locale"}</span>`);
  }
  if (job.alignment_mode === "synced_lrc") {
    pills.push(`<span class="pill" style="color:#86efac; border-color:rgba(34,197,94,0.45);">LRCLIB Sync</span>`);
  } else if (job.alignment_mode === "plain_fuzzy") {
    pills.push(`<span class="pill" style="color:#7dd3fc; border-color:rgba(56,189,248,0.45);">LRCLIB Texte</span>`);
  }
  if (job.review_score !== null && job.review_score !== undefined) {
    const good = job.review_score >= 8;
    const style = good
      ? "color:#86efac; border-color:rgba(34,197,94,0.45);"
      : "color:#fde68a; border-color:rgba(245,158,11,0.5);";
    const label = good ? `IA ${job.review_score}/10` : `IA ${job.review_score}/10 • À vérifier`;
    pills.push(`<span class="pill" style="${style}">${escapeHtml(label)}</span>`);
  }
  return pills.length ? `<div class="song-meta">${pills.join("")}</div>` : "";
}

async function refreshStaging() {
  try {
    const res = await fetch("/api/jobs");
    const jobs = await res.json();
    latestJobs = jobs;
    document.getElementById("staging-count").textContent = jobs.length;
    const container = document.getElementById("staging-list");

    if (!jobs.length) {
      container.innerHTML = `<div class="card muted">Aucune création en cours dans le dossier staging.</div>`;
      return;
    }

    const readyCount = jobs.filter((j) => j.status === "ready").length;
    const activeCount = jobs.filter((j) =>
      ["downloading", "separating", "transcribing", "pitching", "reviewing"].includes(j.status)
    ).length;
    const queuedCount = jobs.filter((j) => j.status === "queued").length;
    const failedCount = jobs.filter((j) => j.status === "failed").length;

    container.innerHTML = "";

    const summary = document.createElement("div");
    summary.className = "card staging-summary";
    summary.innerHTML = `
      <div class="muted">
        <strong>${readyCount}</strong> prêt(s) •
        <strong>${activeCount}</strong> en cours •
        <strong>${queuedCount}</strong> en file
        ${failedCount ? ` • <span style="color:#fca5a5;"><strong>${failedCount}</strong> échec(s)</span>` : ""}
      </div>
      ${readyCount >= 1 ? `<button class="success" type="button" id="promote-all-btn">Tout déplacer (${readyCount})</button>` : ""}
    `;
    const promoteAllBtn = summary.querySelector("#promote-all-btn");
    if (promoteAllBtn) {
      promoteAllBtn.addEventListener("click", async () => {
        promoteAllBtn.disabled = true;
        promoteAllBtn.textContent = "Déplacement...";
        const r = await fetch("/api/jobs/promote-ready", { method: "POST" });
        if (r.ok) {
          await Promise.all([refreshStaging(), loadLibraryPage(true)]);
        }
      });
    }
    container.appendChild(summary);

    jobs.forEach((job) => {
      const row = document.createElement("div");
      row.className = "job-row";
      const statusClass =
        job.status === "ready"
          ? "status-ready"
          : job.status === "failed"
          ? "status-failed"
          : job.status === "queued"
          ? "status-queued"
          : "";
      const coverFile = job.files.find((f) => /\.(jpg|jpeg|png|webp)$/i.test(f));
      const thumbHtml = coverFile
        ? `<img class="mini-thumb" src="/api/jobs/${job.id}/files/${encodePath(coverFile)}" alt="" loading="lazy" />`
        : `<div class="mini-thumb">♪</div>`;

      row.innerHTML = `
        <div class="job-row-top">
          ${thumbHtml}
          <div class="job-main">
            <div class="job-title-line">
              <span class="job-title">${escapeHtml(job.title)}</span>
              ${job.artist ? `<span class="muted">— ${escapeHtml(job.artist)}</span>` : ""}
            </div>
            <div class="job-sub">
              <span>${escapeHtml(job.step_label)}</span>
              <span>•</span>
              <span>${escapeHtml(formatJobTiming(job))}</span>
            </div>
            ${renderJobBadges(job)}
            ${
              job.status !== "ready" && job.status !== "queued"
                ? `<div class="progress-bar"><div class="progress-fill" style="width:${job.progress}%"></div></div>`
                : ""
            }
          </div>
        </div>
        <div class="job-actions">
          <span class="status-pill ${statusClass}">${escapeHtml(job.status)} (${job.progress}%)</span>
          <div class="job-actions-btns">
            ${job.status === "ready" ? `<button class="success" data-action="quick-promote" type="button">Déplacer</button>` : ""}
            ${job.status === "queued" ? `<button class="primary" data-action="quick-force" type="button">Forcer</button>` : ""}
            ${job.status === "failed" ? `<button class="primary" data-action="quick-retry" type="button">Relancer</button>` : ""}
            <button class="secondary" data-action="details" type="button">Détails</button>
          </div>
        </div>
      `;

      row.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        openJobModal(job.id);
      });
      row.querySelector('[data-action="details"]').addEventListener("click", () => openJobModal(job.id));

      const quickPromote = row.querySelector('[data-action="quick-promote"]');
      if (quickPromote) {
        quickPromote.addEventListener("click", async () => {
          quickPromote.disabled = true;
          const r = await fetch(`/api/jobs/${job.id}/promote`, { method: "POST" });
          if (r.ok) await Promise.all([refreshStaging(), loadLibraryPage(true)]);
        });
      }

      const quickRetry = row.querySelector('[data-action="quick-retry"]');
      if (quickRetry) {
        quickRetry.addEventListener("click", async () => {
          await fetch(`/api/jobs/${job.id}/retry`, { method: "POST" });
          await refreshStaging();
        });
      }

      const quickForce = row.querySelector('[data-action="quick-force"]');
      if (quickForce) {
        quickForce.addEventListener("click", async () => {
          quickForce.disabled = true;
          await fetch(`/api/jobs/${job.id}/force-start`, { method: "POST" });
          await refreshStaging();
        });
      }

      container.appendChild(row);
    });

    if (openJobId) {
      const stillExists = jobs.find((j) => j.id === openJobId);
      if (stillExists) {
        updateJobModalLive(stillExists);
      }
    }
  } catch {
    // Keep UI resilient
  }
}

async function openJobModal(jobId) {
  const job = latestJobs.find((j) => j.id === jobId);
  if (!job) return;
  openJobId = jobId;

  const modal = document.getElementById("job-modal");
  document.getElementById("job-modal-title").textContent = job.title;
  document.getElementById("job-modal-sub").textContent = `${job.artist || "Artiste inconnu"} • ${job.folder_name}`;

  const txtFile = job.files.find((f) => f.toLowerCase().endsWith(".txt"));
  const audioFile = job.files.find((f) => /\.(mp3|ogg|wav|m4a|opus)$/i.test(f));
  const videoFile = job.files.find((f) => /\.(mp4|webm|mkv)$/i.test(f));
  const defaultTarget = job.artist ? `${job.artist} - ${job.title}` : job.title;

  const body = document.getElementById("job-modal-body");
  body.innerHTML = `
    <div id="jm-status-box"></div>
    ${
      job.status === "ready" && (audioFile || videoFile)
        ? `<div class="media-box">
            ${videoFile ? `<video id="jm-video" muted playsinline preload="none" style="max-height:240px; margin-bottom:0.5rem; background:#000;" src="/api/jobs/${job.id}/files/${encodePath(videoFile)}"></video>` : ""}
            ${audioFile ? `<audio id="jm-audio" controls preload="none" src="/api/jobs/${job.id}/files/${encodePath(audioFile)}"></audio>` : ""}
            ${audioFile && txtFile ? `<div id="jm-karaoke" style="margin-top:0.6rem;"></div>` : ""}
          </div>`
        : ""
    }
    ${
      job.status === "ready"
        ? `<div class="actions" style="align-items:center;">
            <span class="muted">${t("gapLabel")} :</span>
            <button class="secondary" data-gap="-500" type="button">-500ms</button>
            <button class="secondary" data-gap="-100" type="button">-100ms</button>
            <button class="secondary" data-gap="100" type="button">+100ms</button>
            <button class="secondary" data-gap="500" type="button">+500ms</button>
            <span id="jm-gap-status" class="muted"></span>
          </div>
          <div class="promote-row">
            <input id="jm-target-name" type="text" value="${escapeHtml(defaultTarget)}" placeholder="Nom du dossier cible" />
            <button id="jm-promote" class="success" type="button">Déplacer vers la bibliothèque</button>
          </div>`
        : ""
    }
    <div class="actions">
      ${job.status === "queued" ? `<button id="jm-force" class="primary" type="button">Forcer le démarrage</button>` : ""}
      ${job.status === "ready" ? `<button id="jm-review" class="secondary" type="button">Revue IA (Gemini)</button>` : ""}
      ${job.status === "failed" ? `<button id="jm-retry" class="primary" type="button">Relancer</button>` : ""}
      ${txtFile ? `<button id="jm-btn-txt" class="secondary" type="button">Aperçu .txt</button>` : ""}
      ${job.files.includes("process.log") ? `<button id="jm-btn-log" class="secondary" type="button">Logs complets</button>` : ""}
      <button id="jm-delete" class="danger" type="button">Supprimer</button>
    </div>
    <div id="jm-review-status" class="muted" style="margin-top:0.45rem;"></div>
    <div id="jm-preview" style="margin-top:0.75rem;"></div>
  `;

  updateJobModalLive(job);
  modal.classList.remove("hidden");

  if (job.files.includes("process.log") && job.status !== "ready") {
    loadJobPreview(job.id, "process.log", true);
  }

  let jmKaraokeCtrl = null;
  syncVideoWithAudio(document.getElementById("jm-audio"), document.getElementById("jm-video"));
  if (job.status === "ready" && audioFile && txtFile) {
    fetch(`/api/jobs/${job.id}/files/${encodePath(txtFile)}`)
      .then((r) => (r.ok ? r.text() : ""))
      .then((txt) => {
        const mount = document.getElementById("jm-karaoke");
        const audio = document.getElementById("jm-audio");
        if (mount && audio && txt) {
          jmKaraokeCtrl = attachKaraokeVisualizer(mount, audio, parseUltrastarTxt(txt));
        }
      })
      .catch(() => {});
  }

  body.querySelectorAll("[data-gap]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const delta = Number(btn.dataset.gap);
      const st = document.getElementById("jm-gap-status");
      const r = await fetch(`/api/jobs/${job.id}/shift-gap`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ delta_ms: delta }),
      });
      if (r.ok) {
        const d = await r.json();
        st.textContent = `#GAP: ${d.gap} ms`;
        if (jmKaraokeCtrl) jmKaraokeCtrl.updateGap(d.gap);
        if (txtFile) loadJobPreview(job.id, txtFile, false);
      }
    });
  });

  const promoteBtn = document.getElementById("jm-promote");
  if (promoteBtn) {
    promoteBtn.addEventListener("click", async () => {
      const targetName = document.getElementById("jm-target-name").value.trim();
      const qs = targetName ? `?folder_name=${encodeURIComponent(targetName)}` : "";
      const r = await fetch(`/api/jobs/${job.id}/promote${qs}`, { method: "POST" });
      if (r.ok) {
        closeJobModal();
        await Promise.all([refreshStaging(), loadLibraryPage(true)]);
      }
    });
  }

  const retryBtn = document.getElementById("jm-retry");
  if (retryBtn) {
    retryBtn.addEventListener("click", async () => {
      await fetch(`/api/jobs/${job.id}/retry`, { method: "POST" });
      await refreshStaging();
    });
  }

  const forceBtn = document.getElementById("jm-force");
  if (forceBtn) {
    forceBtn.addEventListener("click", async () => {
      forceBtn.disabled = true;
      await fetch(`/api/jobs/${job.id}/force-start`, { method: "POST" });
      await refreshStaging();
    });
  }

  const reviewBtn = document.getElementById("jm-review");
  if (reviewBtn) {
    reviewBtn.addEventListener("click", async () => {
      const st = document.getElementById("jm-review-status");
      reviewBtn.disabled = true;
      st.textContent = "Revue Gemini en cours...";
      const r = await fetch(`/api/jobs/${job.id}/review`, { method: "POST" });
      const d = await r.json();
      reviewBtn.disabled = false;
      if (r.ok && !d.skipped) {
        st.textContent = `Score ${d.score}/10 • ${d.fixes_applied} correction(s) • ${d.summary}`;
        if (txtFile) loadJobPreview(job.id, txtFile, false);
      } else {
        st.textContent = d.reason || d.detail || "Revue ignorée";
      }
    });
  }

  const txtBtn = document.getElementById("jm-btn-txt");
  if (txtBtn) txtBtn.addEventListener("click", () => loadJobPreview(job.id, txtFile, false));

  const logBtn = document.getElementById("jm-btn-log");
  if (logBtn) logBtn.addEventListener("click", () => loadJobPreview(job.id, "process.log", true));

  document.getElementById("jm-delete").addEventListener("click", async () => {
    await fetch(`/api/jobs/${job.id}`, { method: "DELETE" });
    closeJobModal();
    await refreshStaging();
  });
}

function updateJobModalLive(job) {
  const box = document.getElementById("jm-status-box");
  if (!box) return;
  const statusClass =
    job.status === "ready" ? "status-ready" : job.status === "failed" ? "status-failed" : "";
  box.innerHTML = `
    <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem; flex-wrap:wrap;">
      <span class="status-pill ${statusClass}">${escapeHtml(job.status)} (${job.progress}%)</span>
      <span class="muted">${escapeHtml(formatJobTiming(job))}</span>
    </div>
    <div class="progress-bar"><div class="progress-fill" style="width:${job.progress}%"></div></div>
    <div class="muted" style="margin-top:0.35rem;">${escapeHtml(job.step_label)}</div>
    ${renderJobBadges(job)}
    ${job.review_summary ? `<div class="muted" style="margin-top:0.25rem;">${escapeHtml(job.review_summary)}</div>` : ""}
    ${job.last_log_line ? `<div class="muted" style="font-family:monospace; font-size:0.75rem; margin-top:0.25rem; word-break:break-all;">${escapeHtml(job.last_log_line)}</div>` : ""}
    ${job.error ? `<div class="warn-box" style="border-color:var(--err); color:#fca5a5;">${escapeHtml(job.error)}</div>` : ""}
  `;
}

async function loadJobPreview(jobId, filePath, tailMode) {
  const preview = document.getElementById("jm-preview");
  if (!preview) return;
  const res = await fetch(`/api/jobs/${jobId}/files/${encodePath(filePath)}`);
  const text = await res.text();
  const content = tailMode ? text.slice(-12000) : text.slice(0, 12000);
  preview.innerHTML = `<pre>${escapeHtml(content)}</pre>`;
}

function closeJobModal() {
  openJobId = null;
  document.getElementById("job-modal").classList.add("hidden");
  document.getElementById("job-modal-body").innerHTML = "";
}

document.getElementById("job-modal-close").addEventListener("click", closeJobModal);
document.getElementById("job-modal").addEventListener("click", (e) => {
  if (e.target.id === "job-modal") closeJobModal();
});

/* --- Paginated Library --- */
let libraryItems = [];
let libraryTotal = 0;
let libraryOffset = 0;
let issuesOnly = false;
let aiOnly = false;
let lowScoreOnly = false;
let filterTimer = null;

document.getElementById("ai-filter-btn").addEventListener("click", () => {
  aiOnly = !aiOnly;
  const btn = document.getElementById("ai-filter-btn");
  btn.classList.toggle("primary", aiOnly);
  btn.classList.toggle("secondary", !aiOnly);
  loadLibraryPage(false, false);
});

document.getElementById("low-score-filter-btn").addEventListener("click", () => {
  lowScoreOnly = !lowScoreOnly;
  const btn = document.getElementById("low-score-filter-btn");
  btn.classList.toggle("primary", lowScoreOnly);
  btn.classList.toggle("secondary", !lowScoreOnly);
  loadLibraryPage(false, false);
});

document.getElementById("issues-filter-btn").addEventListener("click", () => {
  issuesOnly = !issuesOnly;
  const btn = document.getElementById("issues-filter-btn");
  btn.classList.toggle("primary", issuesOnly);
  btn.classList.toggle("secondary", !issuesOnly);
  loadLibraryPage(false, false);
});

async function loadLibraryPage(forceRefresh = false, append = false) {
  const q = document.getElementById("library-filter").value.trim();
  const statusEl = document.getElementById("library-status");
  if (!append) {
    libraryOffset = 0;
    statusEl.textContent = "Chargement...";
  }
  try {
    const params = new URLSearchParams({
      q,
      offset: String(libraryOffset),
      limit: String(PAGE_SIZE),
      issues_only: issuesOnly ? "true" : "false",
      ai_only: aiOnly ? "true" : "false",
      low_score_only: lowScoreOnly ? "true" : "false",
      refresh: forceRefresh ? "true" : "false",
    });
    const res = await fetch(`/api/library/page?${params.toString()}`);
    const data = await res.json();
    document.getElementById("library-count").textContent = data.total_all;
    document.getElementById("ai-count").textContent = data.ai_count ?? 0;
    document.getElementById("low-score-count").textContent = data.low_score_count ?? 0;
    document.getElementById("issues-count").textContent = data.issues_count ?? 0;
    libraryTotal = data.total;
    libraryItems = append ? [...libraryItems, ...data.items] : data.items;
    renderLibrary();
  } catch (err) {
    statusEl.textContent = `Erreur de chargement : ${err.message}`;
  }
}

function renderLibrary() {
  const statusEl = document.getElementById("library-status");
  const el = document.getElementById("library-list");

  if (!libraryItems.length) {
    statusEl.textContent = "0 chanson trouvée.";
    el.innerHTML = `<div class="muted" style="margin-top:0.5rem;">Aucune chanson dans la bibliothèque.</div>`;
    return;
  }

  statusEl.textContent = `Affichage de ${libraryItems.length} sur ${libraryTotal} chanson(s).`;

  const grid = document.createElement("div");
  grid.className = "lib-grid";

  libraryItems.forEach((s) => {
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
          ${s.review_score !== null && s.review_score !== undefined ? `<span class="pill" style="${s.review_score >= 8 ? "color:#86efac; border-color:rgba(34,197,94,0.45);" : "color:#fde68a; border-color:rgba(245,158,11,0.5);"}">★ ${s.review_score}/10</span>` : ""}
          ${s.issues && s.issues.length ? `<span class="pill" style="color:#fde68a; border-color:rgba(245,158,11,0.5);">⚠ ${s.issues.length}</span>` : ""}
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

  if (libraryItems.length < libraryTotal) {
    const wrap = document.createElement("div");
    wrap.className = "load-more-wrap";
    wrap.innerHTML = `<button id="load-more-btn" class="secondary" type="button">Afficher plus (${libraryItems.length} / ${libraryTotal})</button>`;
    wrap.querySelector("button").addEventListener("click", () => {
      libraryOffset += PAGE_SIZE;
      loadLibraryPage(false, true);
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
  const videoUrl = song.video_file
    ? `/api/library/${encodeURIComponent(song.folder_name)}/files/${encodePath(song.video_file)}`
    : null;

  const body = document.getElementById("modal-body");
  body.innerHTML = `
    ${coverUrl && !videoUrl ? `<img src="${coverUrl}" alt="" style="width:100%; max-height:220px; object-fit:cover; border-radius:8px; margin-bottom:0.75rem;" />` : ""}
    <div class="song-meta" style="margin-bottom:0.75rem;">
      ${song.ai_generated ? `<span class="pill pill-ai">Généré par IA</span>` : ""}
      ${song.review_score !== null && song.review_score !== undefined ? `<span class="pill" style="${song.review_score >= 8 ? "color:#86efac; border-color:rgba(34,197,94,0.45);" : "color:#fde68a; border-color:rgba(245,158,11,0.5);"}">★ ${song.review_score}/10</span>` : ""}
      ${song.used_reference_lyrics ? `<span class="pill">LRCLIB</span>` : ""}
      ${song.language ? `<span class="pill">${escapeHtml(song.language)}</span>` : ""}
      ${song.bpm ? `<span class="pill">${escapeHtml(song.bpm)} BPM</span>` : ""}
      ${song.gap ? `<span class="pill" id="modal-gap-pill">#GAP: ${escapeHtml(song.gap)}</span>` : `<span class="pill" id="modal-gap-pill">#GAP: 0</span>`}
      ${song.year ? `<span class="pill">${escapeHtml(song.year)}</span>` : ""}
      ${song.genre ? `<span class="pill">${escapeHtml(song.genre)}</span>` : ""}
      <span class="pill">${escapeHtml(song.folder_name)}</span>
    </div>
    ${
      song.issues && song.issues.length
        ? `<div class="warn-box" style="margin-bottom:0.75rem;">${song.issues.map((i) => escapeHtml((I18N[currentLang].issuesMap[i]) || i)).join(" • ")}</div>`
        : ""
    }
    ${
      audioUrl || videoUrl
        ? `<div class="media-box">
            ${videoUrl ? `<video id="lib-video" muted playsinline preload="none" poster="${coverUrl || ""}" style="max-height:240px; margin-bottom:0.5rem; background:#000;" src="${videoUrl}"></video>` : ""}
            ${audioUrl ? `<audio id="lib-audio" controls preload="none" src="${audioUrl}"></audio>` : ""}
            ${audioUrl && song.txt_file ? `<div id="lib-karaoke" style="margin-top:0.6rem;"></div>` : ""}
          </div>`
        : ""
    }
    ${
      song.txt_file
        ? `<div class="actions">
            <button id="lib-review-btn" class="secondary" type="button">Revue IA (Gemini)</button>
            <button id="lib-norm-btn" class="secondary" type="button">Convertir MP3 / H.264</button>
            <button id="lib-regen-btn" class="primary" type="button">Régénérer (.txt IA)</button>
          </div>
          <div id="lib-review-status" class="muted" style="margin-top:0.35rem;"></div>`
        : ""
    }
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
    ${
      song.txt_file
        ? `<details id="lib-expert-details" style="margin-top:0.9rem; border:1px solid rgba(148,163,184,0.2); border-radius:10px; padding:0.65rem 0.8rem; background:rgba(15,23,42,0.5);">
            <summary style="cursor:pointer; font-weight:600; color:#e2e8f0; user-select:none;">Mode expert / Avancé (Décalage #GAP &amp; .txt brut)</summary>
            <div style="margin-top:0.75rem;">
              <div class="muted" style="font-weight:600; margin-bottom:0.35rem;">Décalage des paroles (${t("gapLabel")})</div>
              <div class="actions" style="align-items:center; margin-top:0;">
                <button class="secondary" data-lib-gap="-500" type="button">-500ms</button>
                <button class="secondary" data-lib-gap="-100" type="button">-100ms</button>
                <button class="secondary" data-lib-gap="100" type="button">+100ms</button>
                <button class="secondary" data-lib-gap="500" type="button">+500ms</button>
                <input id="lib-gap-custom" type="number" step="50" placeholder="ms (ex: -250)" style="width:120px; padding:0.35rem 0.5rem;" />
                <button id="lib-gap-apply" class="secondary" type="button">Appliquer</button>
                <span id="lib-gap-status" class="muted">#GAP: ${escapeHtml(song.gap || "0")} ms</span>
              </div>
              <div style="margin-top:0.85rem;">
                <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem; margin-bottom:0.35rem;">
                  <span class="muted" style="font-weight:600;">Fichier .txt brut (${escapeHtml(song.txt_file)})</span>
                  <div style="display:flex; gap:0.4rem;">
                    <button id="lib-copy-txt" class="secondary" type="button">Copier</button>
                    <button id="lib-save-txt" class="primary" type="button">Enregistrer .txt</button>
                  </div>
                </div>
                <textarea id="lib-raw-txt" rows="14" spellcheck="false" style="width:100%; font-family:monospace; font-size:0.8rem; line-height:1.35; background:#070b14; color:#e2e8f0; border:1px solid rgba(148,163,184,0.25); border-radius:8px; padding:0.6rem; resize:vertical;">Chargement des paroles...</textarea>
                <div id="lib-raw-status" class="muted" style="margin-top:0.3rem;"></div>
              </div>
            </div>
          </details>`
        : ""
    }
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
      await loadLibraryPage(true, false);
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
      await loadLibraryPage(true, false);
    }
  });

  let libKaraokeCtrl = null;
  syncVideoWithAudio(document.getElementById("lib-audio"), document.getElementById("lib-video"));

  async function refreshLibraryTxt() {
    if (!song.txt_file) return;
    try {
      const res = await fetch(
        `/api/library/${encodeURIComponent(song.folder_name)}/files/${encodePath(song.txt_file)}`,
        { cache: "no-store" }
      );
      const txt = await res.text();
      const libMount = document.getElementById("lib-karaoke");
      const libAudio = document.getElementById("lib-audio");
      if (libMount && libAudio) {
        libKaraokeCtrl = attachKaraokeVisualizer(libMount, libAudio, parseUltrastarTxt(txt));
      }
      const rawArea = document.getElementById("lib-raw-txt");
      if (rawArea) rawArea.value = txt;
    } catch {
      const rawArea = document.getElementById("lib-raw-txt");
      if (rawArea) rawArea.value = "";
    }
  }

  async function applyGapDelta(delta) {
    if (!Number.isFinite(delta) || delta === 0) return;
    const r = await fetch(`/api/library/${encodeURIComponent(song.folder_name)}/shift-gap`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ delta_ms: Math.round(delta) }),
    });
    if (r.ok) {
      const d = await r.json();
      document.getElementById("modal-gap-pill").textContent = `#GAP: ${d.gap}`;
      const gapSt = document.getElementById("lib-gap-status");
      if (gapSt) gapSt.textContent = `#GAP: ${d.gap} ms`;
      if (libKaraokeCtrl) libKaraokeCtrl.updateGap(d.gap);
      const rawArea = document.getElementById("lib-raw-txt");
      if (rawArea && rawArea.value) {
        rawArea.value = rawArea.value.replace(/^#GAP:.*$/m, `#GAP:${d.gap}`);
      }
      loadLibraryPage(false, false);
    }
  }

  body.querySelectorAll("[data-lib-gap]").forEach((btn) => {
    btn.addEventListener("click", () => applyGapDelta(Number(btn.dataset.libGap)));
  });

  const gapApplyBtn = document.getElementById("lib-gap-apply");
  if (gapApplyBtn) {
    gapApplyBtn.addEventListener("click", () => {
      const customEl = document.getElementById("lib-gap-custom");
      applyGapDelta(Number(customEl ? customEl.value : 0));
    });
  }

  const copyTxtBtn = document.getElementById("lib-copy-txt");
  if (copyTxtBtn) {
    copyTxtBtn.addEventListener("click", async () => {
      const rawArea = document.getElementById("lib-raw-txt");
      const rawSt = document.getElementById("lib-raw-status");
      if (!rawArea) return;
      try {
        await navigator.clipboard.writeText(rawArea.value);
        if (rawSt) rawSt.textContent = "Copié dans le presse-papiers.";
      } catch {
        rawArea.select();
        if (rawSt) rawSt.textContent = "Texte sélectionné (Ctrl+C pour copier).";
      }
    });
  }

  const saveTxtBtn = document.getElementById("lib-save-txt");
  if (saveTxtBtn) {
    saveTxtBtn.addEventListener("click", async () => {
      const rawArea = document.getElementById("lib-raw-txt");
      const rawSt = document.getElementById("lib-raw-status");
      if (!rawArea) return;
      saveTxtBtn.disabled = true;
      if (rawSt) rawSt.textContent = "Enregistrement du .txt...";
      const r = await fetch(`/api/library/${encodeURIComponent(song.folder_name)}/txt`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: rawArea.value }),
      });
      saveTxtBtn.disabled = false;
      if (r.ok) {
        const d = await r.json();
        document.getElementById("modal-gap-pill").textContent = `#GAP: ${d.gap}`;
        const gapSt = document.getElementById("lib-gap-status");
        if (gapSt) gapSt.textContent = `#GAP: ${d.gap} ms`;
        if (rawSt) rawSt.textContent = "Fichier .txt enregistré.";
        await refreshLibraryTxt();
        loadLibraryPage(false, false);
      } else {
        if (rawSt) rawSt.textContent = "Erreur lors de l'enregistrement du .txt.";
      }
    });
  }

  const libReviewBtn = document.getElementById("lib-review-btn");
  if (libReviewBtn) {
    libReviewBtn.addEventListener("click", async () => {
      const st = document.getElementById("lib-review-status");
      libReviewBtn.disabled = true;
      st.textContent = "Revue Gemini en cours...";
      const r = await fetch(`/api/library/${encodeURIComponent(song.folder_name)}/review`, { method: "POST" });
      const d = await r.json();
      libReviewBtn.disabled = false;
      if (r.ok && !d.skipped) {
        st.textContent = `Score ${d.score}/10 • ${d.fixes_applied} correction(s) • ${d.summary}`;
        await refreshLibraryTxt();
      } else {
        st.textContent = d.reason || d.detail || "Revue ignorée";
      }
    });
  }

  const libNormBtn = document.getElementById("lib-norm-btn");
  if (libNormBtn) {
    libNormBtn.addEventListener("click", async () => {
      const st = document.getElementById("lib-review-status");
      libNormBtn.disabled = true;
      st.textContent = "Conversion FFmpeg MP3 / H.264 en cours...";
      const r = await fetch(`/api/library/${encodeURIComponent(song.folder_name)}/normalize-media`, { method: "POST" });
      const d = await r.json();
      libNormBtn.disabled = false;
      if (r.ok) {
        st.textContent = `Converti : ${d.audio_converted.length} audio(s), ${d.video_converted.length} vidéo(s).`;
        loadLibraryPage(true, false);
      } else {
        st.textContent = d.detail || "Erreur de conversion";
      }
    });
  }

  const libRegenBtn = document.getElementById("lib-regen-btn");
  if (libRegenBtn) {
    libRegenBtn.addEventListener("click", async () => {
      const localNote = song.audio_file
        ? "\n(Régénération locale rapide à partir des fichiers existants — sans re-téléchargement YouTube)"
        : "";
      if (!confirm(`Régénérer le .txt pour « ${song.artist} - ${song.title} » dans En cours ?${localNote}`)) return;
      libRegenBtn.disabled = true;
      const r = await fetch(`/api/library/${encodeURIComponent(song.folder_name)}/regenerate`, { method: "POST" });
      libRegenBtn.disabled = false;
      if (r.ok) {
        document.getElementById("modal-close").click();
        await refreshStaging();
        activateTab("staging");
      }
    });
  }

  await refreshLibraryTxt();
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
  clearTimeout(filterTimer);
  filterTimer = setTimeout(() => loadLibraryPage(false, false), 200);
});
document.getElementById("refresh-library").addEventListener("click", () => loadLibraryPage(true, false));

applyLanguage();
loadHealth();
refreshStaging();
loadLibraryPage(false, false);
setInterval(refreshStaging, 3000);

/* --- Settings Modal --- */
const settingsModal = document.getElementById("settings-modal");

document.getElementById("settings-btn").addEventListener("click", async () => {
  const statusEl = document.getElementById("settings-status");
  statusEl.textContent = "";
  const res = await fetch("/api/settings");
  if (res.ok) {
    const s = await res.json();
    document.getElementById("set-driver").value = s.processor_driver || "ultrasinger_local";
    document.getElementById("set-whisper").value = s.whisper_model || "small";
    document.getElementById("set-force-cpu").checked = Boolean(s.force_cpu);
    document.getElementById("set-gotify-url").value = s.gotify_url || "";
    document.getElementById("set-gotify-token").value = "";
    document.getElementById("set-gotify-token").placeholder = s.gotify_token_set
      ? "•••••• (configuré — laisser vide pour conserver)"
      : "Token d'application Gotify";
    document.getElementById("set-modal-url").value = s.modal_endpoint_url || "";
    document.getElementById("set-modal-token").value = "";
    document.getElementById("set-modal-token").placeholder = s.modal_auth_token_set
      ? "•••••• (configuré — laisser vide pour conserver)"
      : "Laisser vide si non utilisé";
    document.getElementById("set-gemini-key").value = "";
    document.getElementById("set-gemini-key").placeholder = s.gemini_api_key_set
      ? "•••••• (configuré — laisser vide pour conserver)"
      : "AIza... (laisser vide si non utilisé)";
    document.getElementById("set-auto-promote").value = String(s.auto_promote_min_score ?? 0);
  }
  settingsModal.classList.remove("hidden");
});

document.getElementById("settings-close").addEventListener("click", () => {
  settingsModal.classList.add("hidden");
});
settingsModal.addEventListener("click", (e) => {
  if (e.target.id === "settings-modal") settingsModal.classList.add("hidden");
});

async function saveSettingsForm() {
  const payload = {
    processor_driver: document.getElementById("set-driver").value,
    whisper_model: document.getElementById("set-whisper").value,
    force_cpu: document.getElementById("set-force-cpu").checked,
    gotify_url: document.getElementById("set-gotify-url").value.trim(),
    modal_endpoint_url: document.getElementById("set-modal-url").value.trim(),
    auto_promote_min_score: Math.min(10, Math.max(0, parseInt(document.getElementById("set-auto-promote").value, 10) || 0)),
  };
  const gTok = document.getElementById("set-gotify-token").value.trim();
  if (gTok) payload.gotify_token = gTok;
  const mTok = document.getElementById("set-modal-token").value.trim();
  if (mTok) payload.modal_auth_token = mTok;
  const gKey = document.getElementById("set-gemini-key").value.trim();
  if (gKey) payload.gemini_api_key = gKey;

  const r = await fetch("/api/settings", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return r.ok;
}

document.getElementById("settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const st = document.getElementById("settings-status");
  st.textContent = "Enregistrement...";
  if (await saveSettingsForm()) {
    st.textContent = "Paramètres enregistrés.";
    loadHealth();
  } else {
    st.textContent = "Erreur lors de l'enregistrement.";
  }
});

document.getElementById("test-gotify-btn").addEventListener("click", async () => {
  const st = document.getElementById("settings-status");
  st.textContent = "Sauvegarde et envoi du test Gotify...";
  await saveSettingsForm();
  const res = await fetch("/api/settings/test-gotify", { method: "POST" });
  const data = await res.json();
  st.textContent = data.ok ? `OK : ${data.detail}` : `Échec : ${data.detail}`;
  st.style.color = data.ok ? "#86efac" : "#fca5a5";
});

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
