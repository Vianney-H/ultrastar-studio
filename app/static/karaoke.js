/**
 * Lightweight HTML5 Canvas UltraStar Karaoke Visualizer (notes + lyrics + playhead).
 */
(() => {
function parseUltrastarTxt(raw) {
  const lines = raw.split(/\r?\n/);
  let bpm = 120;
  let gapMs = 0;
  const phrases = [];
  let currentNotes = [];

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) continue;
    if (line.startsWith("#")) {
      const idx = line.indexOf(":");
      if (idx > 1) {
        const key = line.slice(1, idx).toUpperCase();
        const val = line.slice(idx + 1).trim().replace(",", ".");
        if (key === "BPM") {
          const parsed = parseFloat(val);
          if (!Number.isNaN(parsed) && parsed > 0) bpm = parsed;
        } else if (key === "GAP") {
          const parsed = parseFloat(val);
          if (!Number.isNaN(parsed)) gapMs = parsed;
        }
      }
      continue;
    }

    if (line === "E") break;
    if (line.startsWith("-")) {
      if (currentNotes.length) {
        phrases.push(currentNotes);
        currentNotes = [];
      }
      continue;
    }

    const m = rawLine.match(/^([:*FRG])\s+(-?\d+)\s+(\d+)\s+(-?\d+)\s(.*)$/);
    if (m) {
      currentNotes.push({
        type: m[1],
        start: parseInt(m[2], 10),
        dur: parseInt(m[3], 10),
        pitch: parseInt(m[4], 10),
        text: m[5],
      });
    }
  }
  if (currentNotes.length) phrases.push(currentNotes);
  return { bpm, gapMs, phrases };
}

function attachKaraokeVisualizer(mountEl, audioEl, parsed) {
  let { bpm, gapMs, phrases } = parsed;
  if (!phrases.length) {
    mountEl.innerHTML = `<div class="muted">Aucune note détectée dans le fichier .txt.</div>`;
    return { updateGap: () => {} };
  }

  mountEl.innerHTML = `
    <canvas style="width:100%; height:170px; background:#070b14; border:1px solid rgba(148,163,184,0.2); border-radius:10px; display:block;"></canvas>
    <div data-role="lyrics-cur" style="margin-top:0.55rem; font-size:1.05rem; font-weight:700; text-align:center; min-height:1.6em; line-height:1.4;"></div>
    <div data-role="lyrics-next" class="muted" style="text-align:center; min-height:1.3em; font-size:0.85rem;"></div>
  `;

  const canvas = mountEl.querySelector("canvas");
  const curEl = mountEl.querySelector('[data-role="lyrics-cur"]');
  const nextEl = mountEl.querySelector('[data-role="lyrics-next"]');
  const ctx = canvas.getContext("2d");
  let rafId = null;

  function findPhraseIndex(beat) {
    for (let i = 0; i < phrases.length; i++) {
      const p = phrases[i];
      const end = p[p.length - 1].start + p[p.length - 1].dur;
      if (beat <= end + 4) return i;
    }
    return phrases.length - 1;
  }

  function renderFrame() {
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    if (rect.width > 0 && (canvas.width !== Math.round(rect.width * dpr) || canvas.height !== Math.round(rect.height * dpr))) {
      canvas.width = Math.round(rect.width * dpr);
      canvas.height = Math.round(rect.height * dpr);
    }

    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    const beat = (audioEl.currentTime - gapMs / 1000) * ((bpm * 4) / 60);
    const pIdx = findPhraseIndex(beat);
    const phrase = phrases[pIdx];
    const nextPhrase = phrases[pIdx + 1];

    const pStart = phrase[0].start;
    const pEnd = phrase[phrase.length - 1].start + phrase[phrase.length - 1].dur;
    const span = Math.max(1, pEnd - pStart);

    let minPitch = Infinity;
    let maxPitch = -Infinity;
    for (const n of phrase) {
      if (n.pitch < minPitch) minPitch = n.pitch;
      if (n.pitch > maxPitch) maxPitch = n.pitch;
    }
    const pitchRange = Math.max(8, maxPitch - minPitch + 4);
    const padX = 16 * dpr;
    const padY = 18 * dpr;
    const usableW = Math.max(1, w - padX * 2);
    const usableH = Math.max(1, h - padY * 2);

    // Subtle pitch grid lines
    ctx.strokeStyle = "rgba(148,163,184,0.1)";
    ctx.lineWidth = 1;
    for (let g = 0; g <= 4; g++) {
      const y = padY + (usableH * g) / 4;
      ctx.beginPath();
      ctx.moveTo(padX, y);
      ctx.lineTo(w - padX, y);
      ctx.stroke();
    }

    // Draw note bars
    const barH = Math.max(8 * dpr, usableH / pitchRange);
    for (const n of phrase) {
      const x = padX + ((n.start - pStart) / span) * usableW;
      const bw = Math.max(4 * dpr, (n.dur / span) * usableW);
      const normY = (n.pitch - minPitch + 2) / pitchRange;
      const y = h - padY - normY * usableH - barH / 2;

      const isActive = beat >= n.start && beat <= n.start + n.dur;
      const isPassed = beat > n.start + n.dur;

      if (isActive) {
        ctx.fillStyle = "#22c55e";
      } else if (isPassed) {
        ctx.fillStyle = "rgba(56, 189, 248, 0.45)";
      } else if (n.type === "*") {
        ctx.fillStyle = "#facc15";
      } else if (n.type === "F") {
        ctx.fillStyle = "#64748b";
      } else {
        ctx.fillStyle = "#38bdf8";
      }

      ctx.beginPath();
      ctx.roundRect(x, y, bw, barH, 4 * dpr);
      ctx.fill();
    }

    // Playhead
    if (beat >= pStart - 2 && beat <= pEnd + 2) {
      const px = padX + Math.min(1, Math.max(0, (beat - pStart) / span)) * usableW;
      ctx.strokeStyle = "#f8fafc";
      ctx.lineWidth = 2 * dpr;
      ctx.beginPath();
      ctx.moveTo(px, padY / 2);
      ctx.lineTo(px, h - padY / 2);
      ctx.stroke();
    }

    // Lyrics highlight
    curEl.innerHTML = phrase
      .map((n) => {
        const active = beat >= n.start && beat <= n.start + n.dur;
        const passed = beat > n.start + n.dur;
        const color = active ? "#38bdf8" : passed ? "#86efac" : "#f8fafc";
        const text = n.text
          .replaceAll("&", "&amp;")
          .replaceAll("<", "&lt;")
          .replaceAll(">", "&gt;");
        return `<span style="color:${color};">${text}</span>`;
      })
      .join("");

    nextEl.textContent = nextPhrase ? nextPhrase.map((n) => n.text).join("").trim() : "";

    if (!audioEl.paused && !audioEl.ended) {
      rafId = requestAnimationFrame(renderFrame);
    }
  }

  audioEl.addEventListener("play", () => {
    cancelAnimationFrame(rafId);
    rafId = requestAnimationFrame(renderFrame);
  });
  audioEl.addEventListener("pause", () => {
    cancelAnimationFrame(rafId);
    renderFrame();
  });
  audioEl.addEventListener("seeked", renderFrame);

  renderFrame();
  return {
    updateGap(newGapMs) {
      gapMs = newGapMs;
      renderFrame();
    },
    destroy() {
      cancelAnimationFrame(rafId);
    },
  };
}

function syncVideoWithAudio(audioEl, videoEl) {
  if (!audioEl || !videoEl) return;
  videoEl.muted = true;
  audioEl.addEventListener("play", () => {
    if (Math.abs(videoEl.currentTime - audioEl.currentTime) > 0.3) {
      videoEl.currentTime = audioEl.currentTime;
    }
    videoEl.play().catch(() => {});
  });
  audioEl.addEventListener("pause", () => videoEl.pause());
  audioEl.addEventListener("ended", () => videoEl.pause());
  audioEl.addEventListener("seeked", () => {
    videoEl.currentTime = audioEl.currentTime;
  });
  audioEl.addEventListener("timeupdate", () => {
    if (!audioEl.paused && Math.abs(videoEl.currentTime - audioEl.currentTime) > 0.45) {
      videoEl.currentTime = audioEl.currentTime;
    }
  });
}

window.KaraokeUI = { parseUltrastarTxt, attachKaraokeVisualizer, syncVideoWithAudio };
})();
