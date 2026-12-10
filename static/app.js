/* The Lost & Found Detective — Frontend SPA */

const state = {
  meta: { locations: {}, categories: [], gemini_configured: false },
  dashboard: { items: [], matches: [], notifications: [], agent_events: [], stats: {} },
  role: "all",
  matchFilter: "all",
  selectedLocationId: null,
  uploadDataUrl: null,
  uploadFilename: "",
  uploadClientFeatures: null,
};

const AGENTS_META = [
  {
    name: "IntakeVisionAgent",
    role: "Multimodal Intake & Privacy Guard",
    desc: "Extracts pixel color histograms, dHash fingerprints, brand/material entities, and auto-redacts sensitive PII.",
  },
  {
    name: "DetectiveMatcherAgent",
    role: "4-Signal Autonomous Matcher",
    desc: "Cross-references Lost & Found reports across Visual (30%), Semantic (35%), Spatial (20%), and Temporal (15%) signals.",
  },
  {
    name: "OwnershipVerifierAgent",
    role: "Forensic Challenge & Scoring",
    desc: "Generates bespoke non-public questions from custodian notes and scores claimant answers against anti-fraud gates.",
  },
  {
    name: "NotifierAgent",
    role: "Multi-Channel Outreach",
    desc: "Alerts owners, finders, and campus security across in-app, email, and SMS simulation channels.",
  },
  {
    name: "RecoveryCoordinatorAgent",
    role: "Safe Campus Handoff",
    desc: "Selects optimal campus pickup desks, issues RCV-XXXXXX codes, and closes verified recovery loops.",
  },
];

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtTime(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString([], {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

function toast(msg) {
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  const container = document.getElementById("toastContainer");
  container.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

async function loadInitial() {
  state.meta = await api("/api/meta");
  populateFormSelects();
  await refreshDashboard();
}

async function refreshDashboard() {
  state.dashboard = await api(`/api/dashboard?role=${encodeURIComponent(state.role)}`);
  renderAll();
}

function populateFormSelects() {
  const catSel = document.getElementById("fCategory");
  const invCatSel = document.getElementById("invCatFilter");
  catSel.innerHTML = "";
  invCatSel.innerHTML = `<option value="all">All Categories</option>`;
  state.meta.categories.forEach((c) => {
    catSel.insertAdjacentHTML("beforeend", `<option value="${esc(c)}">${esc(c)}</option>`);
    invCatSel.insertAdjacentHTML("beforeend", `<option value="${esc(c)}">${esc(c)}</option>`);
  });

  const locSel = document.getElementById("fLocation");
  locSel.innerHTML = "";
  Object.entries(state.meta.locations).forEach(([id, meta]) => {
    locSel.insertAdjacentHTML("beforeend", `<option value="${esc(id)}">${esc(meta.name)}</option>`);
  });
}

function renderAll() {
  renderStats();
  renderMatches();
  renderCampusMap();
  renderInventory();
  renderAgentCenter();
  renderNotifications();
}

function prefersReducedMotion() {
  return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function animateCountUp(el, targetVal) {
  const target = Number(targetVal) || 0;
  const prev = Number(el.dataset.val ?? 0);
  el.dataset.val = String(target);

  if (prefersReducedMotion() || prev === target) {
    el.textContent = String(target);
    return;
  }

  if (el._countRaf) cancelAnimationFrame(el._countRaf);
  const start = performance.now();
  const duration = 520;
  const step = (now) => {
    const t = Math.min(1, (now - start) / duration);
    const eased = 1 - Math.pow(1 - t, 3);
    el.textContent = String(Math.round(prev + (target - prev) * eased));
    if (t < 1) {
      el._countRaf = requestAnimationFrame(step);
    } else {
      el.textContent = String(target);
      el._countRaf = null;
    }
  };
  el._countRaf = requestAnimationFrame(step);
}

function renderStats() {
  const s = state.dashboard.stats || {};
  animateCountUp(document.getElementById("kpiLost"), s.total_lost ?? 0);
  animateCountUp(document.getElementById("kpiFound"), s.total_found ?? 0);
  animateCountUp(document.getElementById("kpiMatches"), s.active_matches ?? 0);
  animateCountUp(document.getElementById("kpiVerified"), s.verified_or_recovered ?? 0);
  animateCountUp(document.getElementById("kpiRecovered"), s.recovered_items ?? 0);

  const badge = document.getElementById("notifBadge");
  const unread = s.unread_notifications ?? 0;
  badge.textContent = unread;
  badge.classList.toggle("hidden", unread === 0);

  const visionText = document.getElementById("visionStatusText");
  visionText.textContent = state.dashboard.gemini_configured
    ? "Hybrid Vision: Gemini API + Local Pixel Engine"
    : "Local Image Intelligence Active (Zero-API Mode)";
}

function renderSwatches(item) {
  const colors = item?.visual_features?.dominant_colors || [];
  if (!colors.length) return "";
  return `<div class="swatch-row">${colors
    .slice(0, 3)
    .map(
      (c) =>
        `<span class="swatch"><span class="swatch-dot" style="background:${esc(c.hex)}"></span>${esc(c.name)}</span>`
    )
    .join("")}</div>`;
}

function locName(locId) {
  return state.meta.locations[locId]?.name || locId;
}

function renderMatches() {
  const grid = document.getElementById("matchesGrid");
  const matches = (state.dashboard.matches || []).filter((m) => {
    if (state.matchFilter === "pending") {
      return ["DETECTED", "CHALLENGE_SENT", "NEEDS_REVIEW", "REJECTED"].includes(m.status);
    }
    if (state.matchFilter === "handoff") {
      return ["VERIFIED", "HANDOFF_SCHEDULED"].includes(m.status);
    }
    if (state.matchFilter === "recovered") {
      return m.status === "RECOVERED";
    }
    return true;
  });

  if (!matches.length) {
    grid.innerHTML = `<div class="card muted">No matches in this filter yet. Submit a report or run an Autonomous Agent Sweep.</div>`;
    return;
  }

  grid.innerHTML = matches
    .map((m, idx) => {
      const lost = m.lost_item || {};
      const found = m.found_item || {};
      const pct = Math.round((m.overall_score || 0) * 100);
      const visPct = Math.round((m.visual_score || 0) * 100);
      const semPct = Math.round((m.semantic_score || 0) * 100);
      const spaPct = Math.round((m.spatial_score || 0) * 100);
      const tmpPct = Math.round((m.temporal_score || 0) * 100);

      let actionHtml = "";
      if (["DETECTED", "CHALLENGE_SENT", "REJECTED"].includes(m.status)) {
        actionHtml = `<button class="btn btn-sm btn-indigo" data-action="verify" data-id="${esc(m.id)}">🔐 Verify Ownership</button>`;
      } else if (m.status === "NEEDS_REVIEW") {
        actionHtml = `
          <button class="btn btn-sm btn-amber" data-action="review" data-id="${esc(m.id)}">🛡 Security Review</button>
          <button class="btn btn-sm btn-ghost" data-action="verify" data-id="${esc(m.id)}">Retry Challenge</button>
        `;
      } else if (m.status === "HANDOFF_SCHEDULED" || m.status === "VERIFIED") {
        actionHtml = `<button class="btn btn-sm btn-emerald" data-action="recover" data-id="${esc(m.id)}" data-code="${esc(m.handoff_code)}">✅ Confirm Pickup &amp; Close Case</button>`;
      }

      const handoffBanner =
        m.handoff_code && m.status !== "RECOVERED"
          ? `<div class="handoff-ticket">
               <div>
                 <div class="small bold">📍 ${esc(m.handoff_location)}</div>
                 <div class="small muted">Window: ${esc(m.handoff_slot)}</div>
               </div>
               <div class="pickup-code-box">${esc(m.handoff_code)}</div>
             </div>`
          : "";

      const feedbackNote = m.verification_feedback
        ? `<div class="small muted">${esc(m.verification_feedback)}</div>`
        : "";

      return `
        <article class="match-card card-enter" style="--stagger-index: ${Math.min(idx, 10)}">
          <div class="match-top">
            <div class="match-id-group">
              <span class="code-tag">${esc(m.id)}</span>
              <span class="status-badge st-${esc(m.status)}">${esc(m.status.replace(/_/g, " "))}</span>
            </div>
            <span class="tier-badge tier-${esc(m.confidence_tier)}">${esc(m.confidence_tier)} · ${pct}% Match</span>
          </div>

          <div class="pair-split">
            <div class="item-mini" data-inspect="${esc(lost.id)}">
              <div class="item-mini-head">
                <span class="tag-lost">LOST REPORT</span>
                <span class="muted">${esc(lost.id)}</span>
              </div>
              <div class="item-mini-body">
                ${lost.image_path ? `<img class="thumb" loading="lazy" src="${esc(lost.image_path)}" alt="${esc(lost.title)}" />` : ""}
                <div>
                  <h4>${esc(lost.title)}</h4>
                  <p>📍 ${esc(locName(lost.location_id))}</p>
                  <p>🕒 ${esc(fmtTime(lost.event_time))}</p>
                </div>
              </div>
              ${renderSwatches(lost)}
            </div>

            <div class="item-mini" data-inspect="${esc(found.id)}">
              <div class="item-mini-head">
                <span class="tag-found">FOUND ITEM</span>
                <span class="muted">${esc(found.id)}</span>
              </div>
              <div class="item-mini-body">
                ${found.image_path ? `<img class="thumb" loading="lazy" src="${esc(found.image_path)}" alt="${esc(found.title)}" />` : ""}
                <div>
                  <h4>${esc(found.title)}</h4>
                  <p>📍 ${esc(locName(found.location_id))}</p>
                  <p>🕒 ${esc(fmtTime(found.event_time))}</p>
                </div>
              </div>
              ${renderSwatches(found)}
            </div>
          </div>

          <div class="signals-grid">
            <div class="sig-item">
              <div class="sig-head"><span>Visual</span><span>${visPct}%</span></div>
              <div class="sig-bar"><div class="sig-fill" style="width:${visPct}%;background:#22d3ee"></div></div>
            </div>
            <div class="sig-item">
              <div class="sig-head"><span>Semantic</span><span>${semPct}%</span></div>
              <div class="sig-bar"><div class="sig-fill" style="width:${semPct}%;background:#818cf8"></div></div>
            </div>
            <div class="sig-item">
              <div class="sig-head"><span>Spatial</span><span>${spaPct}%</span></div>
              <div class="sig-bar"><div class="sig-fill" style="width:${spaPct}%;background:#10b981"></div></div>
            </div>
            <div class="sig-item">
              <div class="sig-head"><span>Temporal</span><span>${tmpPct}%</span></div>
              <div class="sig-bar"><div class="sig-fill" style="width:${tmpPct}%;background:#f59e0b"></div></div>
            </div>
          </div>

          <div class="rationale-list">
            ${(m.rationale || []).map((r) => `<span class="rationale-chip">✓ ${esc(r)}</span>`).join("")}
          </div>

          ${handoffBanner}
          ${feedbackNote}

          <div class="match-footer">
            <span class="small muted">Category: ${esc(lost.category || found.category || "Item")}</span>
            <div class="row-gap">${actionHtml}</div>
          </div>
        </article>
      `;
    })
    .join("");
}

function renderCampusMap() {
  const svg = document.getElementById("campusMapSvg");
  const locs = state.meta.locations || {};
  const items = state.dashboard.items || [];
  const matches = state.dashboard.matches || [];

  const counts = {};
  Object.keys(locs).forEach((id) => (counts[id] = { lost: 0, found: 0 }));
  items.forEach((it) => {
    if (it.status === "RECOVERED") return;
    if (!counts[it.location_id]) counts[it.location_id] = { lost: 0, found: 0 };
    counts[it.location_id][it.report_type] += 1;
  });

  // Campus walkways
  const paths = [
    ["sports_arena", "central_library"],
    ["sports_arena", "student_union"],
    ["student_union", "central_library"],
    ["student_union", "hostel_quad"],
    ["hostel_quad", "transit_hub"],
    ["central_library", "engineering_block"],
    ["central_library", "lecture_complex"],
    ["engineering_block", "science_wing"],
    ["lecture_complex", "science_wing"],
    ["lecture_complex", "transit_hub"],
  ];

  let html = `
    <defs>
      <pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse">
        <path d="M 40 0 L 0 0 0 40" fill="none" stroke="rgba(148,163,184,0.07)" stroke-width="1"/>
      </pattern>
    </defs>
    <rect width="960" height="800" fill="url(#grid)" />
  `;

  paths.forEach(([a, b]) => {
    const la = locs[a];
    const lb = locs[b];
    if (!la || !lb) return;
    html += `<line x1="${la.x}" y1="${la.y}" x2="${lb.x}" y2="${lb.y}" stroke="rgba(148,163,184,0.2)" stroke-width="3" stroke-linecap="round"/>`;
  });

  // Match arcs
  matches.forEach((m) => {
    if (m.status === "RECOVERED" || m.status === "REJECTED") return;
    const la = locs[m.lost_item?.location_id];
    const lb = locs[m.found_item?.location_id];
    if (!la || !lb) return;
    if (la === lb) {
      html += `<circle cx="${la.x}" cy="${la.y}" r="42" fill="none" stroke="#22d3ee" stroke-width="2" stroke-dasharray="5 4" opacity="0.65"/>`;
    } else {
      const mx = (la.x + lb.x) / 2;
      const my = (la.y + lb.y) / 2 - 36;
      html += `<path d="M ${la.x} ${la.y} Q ${mx} ${my} ${lb.x} ${lb.y}" fill="none" stroke="#22d3ee" stroke-width="2.5" stroke-dasharray="6 5" opacity="0.75"/>`;
    }
  });

  // Building nodes
  Object.entries(locs).forEach(([id, meta]) => {
    const c = counts[id] || { lost: 0, found: 0 };
    const selected = state.selectedLocationId === id;
    html += `
      <g class="map-node" data-loc="${esc(id)}" style="cursor:pointer">
        <circle cx="${meta.x}" cy="${meta.y}" r="28" fill="${selected ? "#312e81" : "#19233d"}" stroke="${selected ? "#22d3ee" : "#6366f1"}" stroke-width="${selected ? 3.5 : 2}"/>
        <text x="${meta.x}" y="${meta.y + 4}" text-anchor="middle" fill="#e2e8f0" font-size="11" font-weight="700">${esc(meta.zone.split(" ")[0])}</text>
        <text x="${meta.x}" y="${meta.y + 46}" text-anchor="middle" fill="#e2e8f0" font-size="12" font-weight="600">${esc(meta.name)}</text>
        ${
          c.lost > 0
            ? `<circle cx="${meta.x - 22}" cy="${meta.y - 20}" r="11" fill="#f59e0b"/><text x="${meta.x - 22}" y="${meta.y - 16}" text-anchor="middle" fill="#0f172a" font-size="11" font-weight="800">${c.lost}</text>`
            : ""
        }
        ${
          c.found > 0
            ? `<circle cx="${meta.x + 22}" cy="${meta.y - 20}" r="11" fill="#10b981"/><text x="${meta.x + 22}" y="${meta.y - 16}" text-anchor="middle" fill="#0f172a" font-size="11" font-weight="800">${c.found}</text>`
            : ""
        }
      </g>
    `;
  });

  svg.innerHTML = html;
}

function renderInventory() {
  const list = document.getElementById("inventoryList");
  const typeVal = document.getElementById("invTypeFilter").value;
  const catVal = document.getElementById("invCatFilter").value;
  const q = document.getElementById("invSearch").value.trim().toLowerCase();

  const items = (state.dashboard.items || []).filter((it) => {
    if (state.selectedLocationId && it.location_id !== state.selectedLocationId) return false;
    if (typeVal !== "all" && it.report_type !== typeVal) return false;
    if (catVal !== "all" && it.category !== catVal) return false;
    if (q) {
      const hay = `${it.title} ${it.description} ${it.category} ${locName(it.location_id)}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (!items.length) {
    list.innerHTML = `<div class="muted small">No items match the current campus/catalog filters.</div>`;
    return;
  }

  list.innerHTML = items
    .map(
      (it) => `
      <div class="inv-row" data-inspect="${esc(it.id)}">
        ${it.image_path ? `<img class="thumb" loading="lazy" src="${esc(it.image_path)}" alt="${esc(it.title)}" />` : ""}
        <div class="inv-row-main">
          <div class="inv-row-title">
            <span class="${it.report_type === "lost" ? "tag-lost" : "tag-found"}">${it.report_type.toUpperCase()}</span>
            <span>${esc(it.title)}</span>
          </div>
          <div class="inv-row-meta">${esc(it.category)} · ${esc(locName(it.location_id))} · ${esc(fmtTime(it.event_time))}</div>
        </div>
        <span class="status-badge st-${esc(it.status)}">${esc(it.status)}</span>
      </div>
    `
    )
    .join("");
}

function renderAgentCenter() {
  const events = state.dashboard.agent_events || [];
  const countsByAgent = {};
  events.forEach((ev) => {
    countsByAgent[ev.agent_name] = (countsByAgent[ev.agent_name] || 0) + 1;
  });

  document.getElementById("agentNodes").innerHTML = AGENTS_META.map(
    (a, idx) => `
      <div class="agent-node">
        <div class="agent-node-title">${idx + 1}. ${esc(a.name)}</div>
        <div class="small muted">${esc(a.role)}</div>
        <div class="agent-node-desc">${esc(a.desc)}</div>
        <div class="agent-node-stat">⚡ ${countsByAgent[a.name] || 0} recorded actions</div>
      </div>
    `
  ).join("");

  document.getElementById("traceCountLabel").textContent = `${events.length} recent events`;
  document.getElementById("agentTraceFeed").innerHTML = events
    .map(
      (ev) => `
      <div class="trace-item status-${esc(ev.status)}">
        <div class="trace-head">
          <div>
            <span class="trace-agent">${esc(ev.agent_name)}</span>
            <span class="code-tag">${esc(ev.action)}</span>
            <span class="code-tag">${esc(ev.workflow_id)}</span>
          </div>
          <span class="muted">${esc(fmtTime(ev.created_at))} · ${ev.duration_ms}ms</span>
        </div>
        <p class="trace-summary">${esc(ev.summary)}</p>
      </div>
    `
    )
    .join("");
}

function renderNotifications() {
  const notifs = state.dashboard.notifications || [];
  document.getElementById("notifRoleHint").textContent =
    state.role === "all" ? "Showing all campus alerts" : `Filtered for ${state.role.toUpperCase()} view`;
  const container = document.getElementById("notifList");
  if (!notifs.length) {
    container.innerHTML = `<p class="muted small">No notifications for this persona.</p>`;
    return;
  }
  container.innerHTML = notifs
    .map(
      (n) => `
      <div class="notif-card ${n.is_read ? "" : "unread"}">
        <div class="match-top">
          <span class="code-tag">${esc(n.recipient_role.toUpperCase())} · ${esc(n.channel)}</span>
          <span class="muted small">${esc(fmtTime(n.created_at))}</span>
        </div>
        <div class="bold small" style="margin-top:6px">${esc(n.title)}</div>
        <div class="small muted" style="margin-top:4px">${esc(n.message)}</div>
      </div>
    `
    )
    .join("");
}

// Modals & Interactive Workflows
let lastFocusedElement = null;

function openModal(id) {
  const el = document.getElementById(id);
  if (!el) return;
  lastFocusedElement = document.activeElement;
  el.classList.remove("hidden");
  el.setAttribute("aria-hidden", "false");
  const focusTarget = el.querySelector("input:not([type='hidden']), select, textarea, button:not([data-close])");
  if (focusTarget) {
    requestAnimationFrame(() => focusTarget.focus());
  }
}
function closeModal(id) {
  const el = document.getElementById(id);
  if (!el) return;
  el.classList.add("hidden");
  el.setAttribute("aria-hidden", "true");
  if (lastFocusedElement && typeof lastFocusedElement.focus === "function") {
    lastFocusedElement.focus();
    lastFocusedElement = null;
  }
}

function openReportModal(type) {
  document.getElementById("reportForm").reset();
  document.getElementById("fReportType").value = type;
  document.getElementById("reportModalTitle").textContent =
    type === "lost" ? "📢 Report Lost Item" : "📦 Submit Found Item";
  const nowLocal = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  document.getElementById("fEventTime").value = nowLocal;

  state.uploadDataUrl = null;
  state.uploadFilename = "";
  state.uploadClientFeatures = null;
  document.getElementById("uploadPreviewImg").classList.add("hidden");
  document.getElementById("uploadPlaceholder").classList.remove("hidden");
  document.getElementById("canvasIntelBox").classList.add("hidden");
  openModal("reportModal");
}

function generateDemoItemImage(type) {
  const canvas = document.createElement("canvas");
  canvas.width = 160;
  canvas.height = 120;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = type === "lost" ? "#eef2f6" : "#e3e8ee";
  ctx.fillRect(0, 0, 160, 120);
  // Draw sleek red laptop sleeve / hard shell
  const shift = type === "lost" ? -3 : 4;
  ctx.fillStyle = "#b91c1c";
  ctx.fillRect(28 + shift, 24, 104, 72);
  ctx.fillStyle = "#1e293b";
  ctx.fillRect(34 + shift, 30, 92, 8);
  ctx.fillStyle = "#facc15";
  ctx.beginPath();
  ctx.arc(108 + shift, 74, 9, 0, Math.PI * 2);
  ctx.fill();
  const dataUrl = canvas.toDataURL("image/png");
  extractCanvasFeaturesFromDataUrl(dataUrl, `demo_${type}.png`);
}

function extractCanvasFeaturesFromDataUrl(dataUrl, filename) {
  state.uploadDataUrl = dataUrl;
  state.uploadFilename = filename;
  const preview = document.getElementById("uploadPreviewImg");
  preview.src = dataUrl;
  preview.classList.remove("hidden");
  document.getElementById("uploadPlaceholder").classList.add("hidden");

  const img = new Image();
  img.onload = () => {
    const c = document.createElement("canvas");
    c.width = 32;
    c.height = 32;
    const ctx = c.getContext("2d");
    ctx.drawImage(img, 0, 0, 32, 32);
    const data = ctx.getImageData(0, 0, 32, 32).data;
    const rgb = [];
    let rSum = 0, gSum = 0, bSum = 0, cnt = 0;
    for (let i = 0; i < data.length; i += 4) {
      rgb.push(data[i], data[i + 1], data[i + 2]);
      if (data[i] < 235 || data[i + 1] < 235 || data[i + 2] < 235) {
        rSum += data[i];
        gSum += data[i + 1];
        bSum += data[i + 2];
        cnt++;
      }
    }
    state.uploadClientFeatures = {
      width: img.naturalWidth || img.width,
      height: img.naturalHeight || img.height,
      sample_rgb: rgb,
    };
    const avgHex = cnt
      ? "#" +
        [rSum / cnt, gSum / cnt, bSum / cnt]
          .map((v) => Math.round(v).toString(16).padStart(2, "0"))
          .join("")
      : "#94a3b8";

    document.getElementById("canvasIntelBox").classList.remove("hidden");
    document.getElementById("previewSwatches").innerHTML = `<span class="swatch"><span class="swatch-dot" style="background:${avgHex}"></span>Foreground Tone ${avgHex.toUpperCase()}</span>`;
    document.getElementById("previewMeta").textContent = `${state.uploadClientFeatures.width}x${state.uploadClientFeatures.height}px · 1,024 spatial RGB samples ready`;
  };
  img.src = dataUrl;
}

function openVerifyModal(matchId) {
  const match = state.dashboard.matches.find((m) => m.id === matchId);
  if (!match) return;
  document.getElementById("vMatchId").value = matchId;
  document.getElementById("verifySubtitle").textContent =
    `Match ${match.id}: "${match.lost_item?.title}" ↔ "${match.found_item?.title}"`;
  const wrap = document.getElementById("verifyQuestionsWrap");
  const qs = match.verification_questions || [];
  wrap.innerHTML = qs
    .map(
      (q, i) => `
      <div class="q-card">
        <label class="small bold" for="vq_${i}">${esc(q.id || `Q${i + 1}`)}. ${esc(q.prompt)}</label>
        <div class="muted small">${esc(q.hint || "")}</div>
        <input type="text" id="vq_${i}" data-q-input required placeholder="Enter your specific answer..." />
      </div>
    `
    )
    .join("");
  const fb = document.getElementById("verifyFeedbackBanner");
  if (match.verification_feedback) {
    fb.textContent = match.verification_feedback;
    fb.classList.remove("hidden");
  } else {
    fb.classList.add("hidden");
  }
  openModal("verifyModal");
}

function openReviewModal(matchId) {
  const match = state.dashboard.matches.find((m) => m.id === matchId);
  if (!match) return;
  document.getElementById("rMatchId").value = matchId;
  const answers = match.claimant_answers || [];
  const qs = match.verification_questions || [];
  document.getElementById("reviewDetails").innerHTML = `
    <div class="info-callout">
      <strong>Match ${esc(match.id)}</strong> · Automated Score: ${Math.round((match.verification_score || 0) * 100)}%
      <div class="small muted" style="margin-top:4px">${esc(match.verification_feedback)}</div>
    </div>
    ${qs
      .map(
        (q, i) => `
      <div class="q-card">
        <div class="small bold">${esc(q.prompt)}</div>
        <div class="small">Claimant Answer: <strong>${esc(answers[i] || "(blank)")}</strong></div>
      </div>
    `
      )
      .join("")}
  `;
  openModal("reviewModal");
}

function openItemInspector(itemId) {
  const item = state.dashboard.items.find((it) => it.id === itemId);
  if (!item) return;
  document.getElementById("itemModalTitle").textContent = item.title;
  document.getElementById("itemModalSub").textContent = `${item.id} · ${item.report_type.toUpperCase()} · ${item.category}`;
  const attrs = item.extracted_attrs || {};
  const vf = item.visual_features || {};
  document.getElementById("itemModalBody").innerHTML = `
    <div style="display:flex;gap:14px;flex-wrap:wrap;align-items:flex-start">
      ${item.image_path ? `<img src="${esc(item.image_path)}" alt="${esc(item.title)}" style="width:180px;border-radius:10px;border:1px solid var(--border)" />` : ""}
      <div style="flex:1;min-width:220px">
        <p style="margin-top:0">${esc(item.description)}</p>
        <div class="small muted">📍 ${esc(locName(item.location_id))} ${item.location_detail ? `(${esc(item.location_detail)})` : ""}</div>
        <div class="small muted">🕒 ${esc(fmtTime(item.event_time))}</div>
        <div class="small muted">👤 Reported by ${esc(item.reporter_name)}</div>
        ${item.has_private_details ? `<div class="small text-amber" style="margin-top:6px">🔒 Confidential custodian/owner verification notes stored securely (hidden from public view).</div>` : ""}
      </div>
    </div>
    <div class="info-callout" style="margin-top:14px">
      <strong>Image Intelligence &amp; NLP Extraction</strong>
      <div style="margin-top:8px">${renderSwatches(item) || '<span class="muted small">No visual colors extracted</span>'}</div>
      <div class="small muted" style="margin-top:8px">
        dHash: <code>${esc(vf.dhash || "N/A")}</code> ·
        Brands: ${esc((attrs.brands || []).join(", ") || "None")} ·
        Cues: ${esc((attrs.distinguishing_cues || []).join(", ") || "None")}
      </div>
    </div>
  `;
  openModal("itemModal");
}

// Event Wiring
document.addEventListener("DOMContentLoaded", () => {
  loadInitial().catch((e) => toast(`Init error: ${e.message}`));

  // Tabs
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((b) => {
        b.classList.remove("active");
        b.setAttribute("aria-selected", "false");
      });
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      btn.setAttribute("aria-selected", "true");
      document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
    });
  });

  // Match filters
  document.getElementById("matchStatusFilters").addEventListener("click", (e) => {
    const pill = e.target.closest(".pill");
    if (!pill) return;
    document.querySelectorAll("#matchStatusFilters .pill").forEach((p) => p.classList.remove("active"));
    pill.classList.add("active");
    state.matchFilter = pill.dataset.status;
    renderMatches();
  });

  // Role switcher
  document.getElementById("roleSelect").addEventListener("change", (e) => {
    state.role = e.target.value;
    refreshDashboard();
  });

  // Header buttons
  document.getElementById("btnOpenLost").addEventListener("click", () => openReportModal("lost"));
  document.getElementById("btnOpenFound").addEventListener("click", () => openReportModal("found"));
  document.getElementById("btnSettings").addEventListener("click", () => openModal("settingsModal"));

  const triggerSweep = async () => {
    try {
      const res = await api("/api/sweep", { method: "POST", body: "{}" });
      toast(`Autonomous Sweep complete: ${res.total_active_matches} active matches (${res.new_matches} newly discovered).`);
      await refreshDashboard();
    } catch (err) {
      toast(err.message);
    }
  };
  document.getElementById("btnRunSweep").addEventListener("click", triggerSweep);
  document.getElementById("btnSweepFromAgents").addEventListener("click", triggerSweep);

  // Notifications drawer
  const notifDrawer = document.getElementById("notifDrawer");
  notifDrawer.setAttribute("aria-hidden", "true");
  document.getElementById("btnNotifs").addEventListener("click", () => {
    const isHidden = notifDrawer.classList.toggle("hidden");
    notifDrawer.setAttribute("aria-hidden", String(isHidden));
  });
  document.getElementById("btnCloseNotifs").addEventListener("click", () => {
    notifDrawer.classList.add("hidden");
    notifDrawer.setAttribute("aria-hidden", "true");
  });
  document.getElementById("btnMarkAllRead").addEventListener("click", async () => {
    await api("/api/notifications/read", { method: "POST", body: "{}" });
    await refreshDashboard();
  });

  // Modal close buttons, backdrop click & Escape key
  document.querySelectorAll("[data-close]").forEach((btn) => {
    btn.addEventListener("click", () => closeModal(btn.dataset.close));
  });
  document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
    backdrop.setAttribute("role", "dialog");
    backdrop.setAttribute("aria-modal", "true");
    backdrop.setAttribute("aria-hidden", "true");
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) closeModal(backdrop.id);
    });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    document.querySelectorAll(".modal-backdrop:not(.hidden)").forEach((m) => closeModal(m.id));
    if (!notifDrawer.classList.contains("hidden")) {
      notifDrawer.classList.add("hidden");
      notifDrawer.setAttribute("aria-hidden", "true");
    }
  });

  // File upload preview
  document.getElementById("fImageInput").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => extractCanvasFeaturesFromDataUrl(reader.result, file.name);
    reader.readAsDataURL(file);
  });

  // Demo autofill button
  document.getElementById("btnFillDemo").addEventListener("click", () => {
    const type = document.getElementById("fReportType").value;
    document.getElementById("fCategory").value = "Electronics";
    document.getElementById("fLocation").value = "central_library";
    if (type === "lost") {
      document.getElementById("fTitle").value = "Crimson MacBook Pro Sleeve with Yellow Star Sticker";
      document.getElementById("fLocationDetail").value = "Central Library 3rd Floor Cubicle 9";
      document.getElementById("fDescription").value = "Left my crimson red neoprene laptop sleeve with a yellow star sticker on the corner.";
      document.getElementById("fPrivate").value = "Inside sleeve: silver Logitech wireless mouse and USB-C hub serial 4418.";
      document.getElementById("fName").value = "Priya Nair";
      document.getElementById("fContact").value = "priya.nair@campus.edu";
    } else {
      document.getElementById("fTitle").value = "Red Laptop Sleeve with Yellow Circle Sticker";
      document.getElementById("fLocationDetail").value = "Central Library 3rd Floor Study Carrel";
      document.getElementById("fDescription").value = "Found a red laptop sleeve with a yellow sticker near the 3rd floor cubicles.";
      document.getElementById("fPrivate").value = "Contains Logitech mouse and USB-C hub with serial 4418.";
      document.getElementById("fName").value = "Library Patrol";
      document.getElementById("fContact").value = "libpatrol@campus.edu";
    }
    generateDemoItemImage(type);
  });

  // Submit Lost / Found Report
  document.getElementById("reportForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("btnSubmitReport");
    btn.disabled = true;
    btn.textContent = "Agents Analyzing...";
    try {
      const payload = {
        report_type: document.getElementById("fReportType").value,
        title: document.getElementById("fTitle").value,
        category: document.getElementById("fCategory").value,
        location_id: document.getElementById("fLocation").value,
        location_detail: document.getElementById("fLocationDetail").value,
        event_time: new Date(document.getElementById("fEventTime").value).toISOString(),
        description: document.getElementById("fDescription").value,
        private_details: document.getElementById("fPrivate").value,
        reporter_name: document.getElementById("fName").value,
        reporter_contact: document.getElementById("fContact").value,
        image_data_url: state.uploadDataUrl,
        image_filename: state.uploadFilename,
        client_visual_features: state.uploadClientFeatures,
      };
      const res = await api("/api/items", { method: "POST", body: JSON.stringify(payload) });
      closeModal("reportModal");
      toast(
        `IntakeVisionAgent indexed ${res.item.id}. DetectiveMatcherAgent found ${res.matches_discovered.length} match(es)!`
      );
      await refreshDashboard();
    } catch (err) {
      toast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Run Multi-Agent Intake & Match";
    }
  });

  // Match Grid delegated actions
  document.getElementById("matchesGrid").addEventListener("click", async (e) => {
    const inspectCard = e.target.closest("[data-inspect]");
    if (inspectCard) {
      openItemInspector(inspectCard.dataset.inspect);
      return;
    }
    const btn = e.target.closest("[data-action]");
    if (!btn) return;
    const action = btn.dataset.action;
    const matchId = btn.dataset.id;
    if (action === "verify") {
      openVerifyModal(matchId);
    } else if (action === "review") {
      openReviewModal(matchId);
    } else if (action === "recover") {
      try {
        await api(`/api/matches/${encodeURIComponent(matchId)}/recover`, {
          method: "POST",
          body: JSON.stringify({ pickup_code: btn.dataset.code || "" }),
        });
        toast(`Recovery confirmed for ${matchId}! Case closed.`);
        await refreshDashboard();
      } catch (err) {
        toast(err.message);
      }
    }
  });

  // Submit Verification Form
  document.getElementById("verifyForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const matchId = document.getElementById("vMatchId").value;
    const answers = [...document.querySelectorAll("[data-q-input]")].map((el) => el.value);
    const preferred_slot = document.getElementById("vSlot").value;
    try {
      const res = await api(`/api/matches/${encodeURIComponent(matchId)}/verify`, {
        method: "POST",
        body: JSON.stringify({ answers, preferred_slot }),
      });
      const st = res.match.status;
      if (st === "HANDOFF_SCHEDULED" || st === "VERIFIED") {
        closeModal("verifyModal");
        toast(`Ownership Verified! Pickup Code: ${res.match.handoff_code} at ${res.match.handoff_location}`);
      } else {
        const fb = document.getElementById("verifyFeedbackBanner");
        fb.textContent = res.match.verification_feedback;
        fb.classList.remove("hidden");
        toast(`Verification status: ${st}`);
      }
      await refreshDashboard();
    } catch (err) {
      toast(err.message);
    }
  });

  // Staff Review actions
  const submitReview = async (decision) => {
    const matchId = document.getElementById("rMatchId").value;
    const staff_note = document.getElementById("rNote").value;
    try {
      await api(`/api/matches/${encodeURIComponent(matchId)}/review`, {
        method: "POST",
        body: JSON.stringify({ decision, staff_note }),
      });
      closeModal("reviewModal");
      toast(`Security officer ${decision}d ${matchId}.`);
      await refreshDashboard();
    } catch (err) {
      toast(err.message);
    }
  };
  document.getElementById("btnReviewApprove").addEventListener("click", () => submitReview("approve"));
  document.getElementById("btnReviewReject").addEventListener("click", () => submitReview("reject"));

  // Map & Inventory interactions
  document.getElementById("campusMapSvg").addEventListener("click", (e) => {
    const node = e.target.closest("[data-loc]");
    if (!node) return;
    const loc = node.dataset.loc;
    state.selectedLocationId = state.selectedLocationId === loc ? null : loc;
    renderCampusMap();
    renderInventory();
  });
  document.getElementById("btnClearLocFilter").addEventListener("click", () => {
    state.selectedLocationId = null;
    renderCampusMap();
    renderInventory();
  });
  ["invTypeFilter", "invCatFilter", "invSearch"].forEach((id) => {
    document.getElementById(id).addEventListener("input", renderInventory);
  });
  document.getElementById("inventoryList").addEventListener("click", (e) => {
    const row = e.target.closest("[data-inspect]");
    if (row) openItemInspector(row.dataset.inspect);
  });

  // Settings form
  document.getElementById("settingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const gemini_api_key = document.getElementById("sGeminiKey").value;
    try {
      const res = await api("/api/settings", {
        method: "POST",
        body: JSON.stringify({ gemini_api_key }),
      });
      closeModal("settingsModal");
      toast(res.gemini_configured ? "Gemini Vision API configured!" : "Switched to Local Image Intelligence mode.");
      await refreshDashboard();
    } catch (err) {
      toast(err.message);
    }
  });
});
