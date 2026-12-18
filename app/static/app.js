// MotoScan — Art-Directed Polaris + Workshop Orange UX
// Features: Progressive Disclosure, Auto-Save, Paper Line Sync, Swiss-Grid Alignment

const state = {
  view: "home",
  activeDocId: null,
  homeFilter: "all", // all | pending | approved | completed
  showPaper: true,
  manualChecklist: false,
  expandedLineIds: new Set(),
  highlightLine: null,
  activePageIndex: 0,
  stagedPages: [], // [{ id, filename, mimeType, dataUrl }]
  zoomPct: 100,
  dashboard: null,
  ordersImportDraft: null,
  currentUserId: localStorage.getItem("motoscan_user_id") || "00000000-0000-0000-0000-000000000010",
  currentUser: null,
  users: [],
  googleEnabled: false,
  googleClientId: "",
  amplitudeApiKey: "",
  amplitudeReady: false,
  onboardingStep: 0,
  onboardingSyncResult: null, // { filename, lines_imported, orders_created, resynced_docs }
  renderSeq: 0,
};

// --- Amplitude Analytics Wrapper ---

function initAmplitude(apiKey, user = null, retries = 15) {
  if (!apiKey) return;
  if (window.amplitude?.init) {
    if (!state.amplitudeReady) {
      window.amplitude.init(apiKey, user?.email || undefined, {
        defaultTracking: { sessions: true, pageViews: true, formInteractions: false, fileDownloads: true },
      });
      state.amplitudeReady = true;
    }
    if (user?.email) {
      identifyAmplitudeUser(user);
    }
  } else if (retries > 0) {
    setTimeout(() => initAmplitude(apiKey, user, retries - 1), 250);
  }
}

function identifyAmplitudeUser(user) {
  if (!state.amplitudeReady || !window.amplitude || !user?.email) return;
  try {
    window.amplitude.setUserId(user.email);
    if (window.amplitude.Identify) {
      const idObj = new window.amplitude.Identify()
        .set("email", user.email)
        .set("full_name", user.full_name || "")
        .set("role", user.role || "")
        .set("auth_mode", state.googleEnabled ? "google" : "demo");
      window.amplitude.identify(idObj);
    }
  } catch (_) {}
}

function trackEvent(eventName, props = {}) {
  if (!state.amplitudeReady || !window.amplitude?.track) return;
  try {
    window.amplitude.track(eventName, {
      ...props,
      user_role: state.currentUser?.role || "anonymous",
      google_login_enabled: state.googleEnabled,
    });
  } catch (_) {}
}

const ROLE_LABELS = {
  admin: "מנהל מוסך",
  staff: "מחסנאי",
  viewer: "הנהלת חשבונות (צפייה)",
};

const PERM_LABELS = [
  ["can_scan", "צילום והעלאת תעודות"],
  ["can_edit_lines", "עריכת כמויות ומק\"טים"],
  ["can_approve", "אישור סופי של תעודה"],
  ["can_export_nesher", "קבצי נשר (ייבוא/ייצוא)"],
  ["can_edit_pricing", "שינוי כללי תמחור"],
  ["can_manage_users", "ניהול עובדים והרשאות"],
];

function hasPerm(key) {
  return Boolean(state.currentUser?.permissions?.[key]);
}

function syncUserSwitcher(currentUser, users) {
  if (currentUser) state.currentUser = currentUser;
  if (Array.isArray(users) && users.length) state.users = users;
  const sel = document.getElementById("userSwitcher");
  if (!sel || !state.users.length) return;
  const activeUsers = state.users.filter((u) => u.is_active);
  sel.innerHTML = activeUsers
    .map(
      (u) =>
        `<option value="${esc(u.id)}" ${u.id === state.currentUser?.id ? "selected" : ""}>${esc(u.full_name)}</option>`
    )
    .join("");
}

const DOC_TYPE_HE = {
  delivery_note: "תעודת משלוח",
  invoice: "חשבונית מס",
  receipt_invoice: "חשבונית מס/קבלה",
  credit_note: "תעודת זיכוי",
};

const ICONS = {
  camera: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3Z"/><circle cx="12" cy="13" r="3"/></svg>`,
  file: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6"/><path d="M16 13H8"/><path d="M16 17H8"/></svg>`,
  check: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>`,
  download: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>`,
  upload: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>`,
  list: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>`,
  copy: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>`,
  send: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>`,
  arrowRight: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="5" y1="12" x2="19" y2="12"/><polyline points="12 5 19 12 12 19"/></svg>`,
  search: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>`,
  alert: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>`,
  edit: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>`,
  refresh: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/></svg>`,
};

// --- Helpers ---

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: {
      "Content-Type": "application/json",
      "X-User-Id": state.currentUserId,
      ...(options.headers || {}),
    },
    ...options,
  });
  if (!res.ok) {
    let msg = "אירעה שגיאה, נסה שוב";
    try {
      const d = await res.json();
      if (d.error) msg = d.error;
    } catch (_) {}
    throw new Error(msg);
  }
  return res.json();
}

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// Always 2 decimals, crisp spacing between ₪ and digits
function money(n) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
  const formatted = Number(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return `<span class="money">₪\u2009${formatted}</span>`;
}

function moneyPlain(n) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
  return `₪ ${Number(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function supInitial(name) {
  const clean = String(name || "ס").trim();
  return clean.charAt(0) || "ס";
}

function supToneClass(name) {
  const s = String(name || "");
  if (s.includes("מטרו")) return "sup-tone-0";
  if (s.includes("אבניר")) return "sup-tone-1";
  if (s.includes("אופנועית")) return "sup-tone-2";
  return "sup-tone-3";
}

function showToast(msg, type = "") {
  const box = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 3000);
}

function setLoading(show, title = "קורא את התעודה...", desc = "בודק פריטים, כמויות ומחירים מול ההזמנות הפתוחות") {
  document.getElementById("loadingTitle").textContent = title;
  document.getElementById("loadingDesc").textContent = desc;
  document.getElementById("loadingOverlay").classList.toggle("hidden", !show);
}

function copyVal(val, label) {
  navigator.clipboard?.writeText(String(val));
  showToast(`הועתק ${label}: ${val}`, "success");
}

function openCameraPicker() {
  document.getElementById("globalFileInput").click();
}

function tip(text, alignLeft = false) {
  return `<span class="tip-wrap ${alignLeft ? "tip-left" : ""}"><button type="button" class="tip-btn" onclick="toggleTip(this, event)" aria-label="הסבר">?</button><span class="tip-bubble">${esc(text)}</span></span>`;
}

function toggleTip(btn, ev) {
  ev.preventDefault();
  ev.stopPropagation();
  const wrap = btn.closest(".tip-wrap");
  const wasOpen = wrap.classList.contains("open");
  document.querySelectorAll(".tip-wrap.open").forEach((el) => el.classList.remove("open"));
  if (!wasOpen) wrap.classList.add("open");
}

// Unified Status Grammar:
// Red = Exceptions | Amber = Pending Review | Workshop Orange = Approved (Next: Nesher) | Green = Completed
function docStatusBadge(doc, overrideExceptionCount = null) {
  if (doc.status === "has_exceptions") {
    const c = overrideExceptionCount !== null ? overrideExceptionCount : (doc.exception_count || 1);
    return `<span class="badge badge-danger"><span class="dot dot-red"></span>צריך לבדוק (${c} ${c === 1 ? "דבר" : "דברים"})</span>`;
  }
  if (doc.status === "needs_review") {
    return `<span class="badge badge-warning"><span class="dot dot-amber"></span>מוכן לאישור שלך</span>`;
  }
  if (doc.status === "approved") {
    return `<span class="badge badge-accent"><span class="dot dot-orange"></span>אושר – מוכן להורדה לנשר</span>`;
  }
  if (doc.status === "exported") {
    return `<span class="badge badge-success"><span class="dot dot-green"></span>כבר הורד לנשר</span>`;
  }
  return `<span class="badge badge-neutral">בטיפול</span>`;
}

// --- Navigation (Race-Condition Guarded) ---

function setView(view, docId = null) {
  state.view = view;
  if (docId !== null) {
    if (state.activeDocId !== docId) {
      state.expandedLineIds = new Set();
      state.highlightLine = null;
      state.activePageIndex = 0;
    }
    state.activeDocId = docId;
    state.manualChecklist = false;
  }
  document.querySelectorAll(".nav-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === view);
  });
  trackEvent("screen_viewed", { screen: view, doc_id: docId || undefined });
  window.scrollTo({ top: 0, behavior: "instant" });
  render();
}

async function render() {
  const seq = ++state.renderSeq;
  const root = document.getElementById("viewRoot");
  try {
    if (state.view === "home") await renderHome(root, seq);
    else if (state.view === "review") await renderReview(root, state.activeDocId, seq);
    else if (state.view === "orders") await renderOrders(root, seq);
    else if (state.view === "archive") await renderArchive(root, seq);
    else if (state.view === "settings") await renderSettings(root, seq);
  } catch (err) {
    if (seq !== state.renderSeq) return;
    root.innerHTML = `<div class="card card-pad" style="color:var(--danger);font-weight:600">${esc(err.message)}</div>`;
  }
}

const ART = {
  scanTile: `<svg width="42" height="42" viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M8 15V10a2 2 0 0 1 2-2h5"/><path d="M40 15V10a2 2 0 0 0-2-2h-5"/><path d="M8 33v5a2 2 0 0 0 2 2h5"/><path d="M40 33v5a2 2 0 0 1-2 2h-5"/><rect x="14" y="14" width="20" height="20" rx="3" stroke-opacity="0.75"/><line x1="10" y1="24" x2="38" y2="24" stroke-width="2.8"/></svg>`,
  nesherTile: `<svg width="42" height="42" viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M28 8H14a4 4 0 0 0-4 4v24a4 4 0 0 0 4 4h20a4 4 0 0 0 4-4V18L28 8Z"/><path d="M28 8v10h10"/><path d="M18 27h12"/><path d="M18 33h8"/><path d="M24 21v12" stroke-opacity="0.5"/></svg>`,
};

function formatSyncAge(hours) {
  if (hours === null || hours === undefined) return "מעולם לא עודכן";
  if (hours < 1) return "לפני פחות משעה";
  const rounded = Math.round(hours);
  if (rounded === 1) return "לפני שעה";
  if (rounded < 24) return `לפני ${rounded} שעות`;
  const days = Math.floor(rounded / 24);
  const rem = rounded % 24;
  if (days === 1 && rem === 0) return "לפני יממה";
  if (days === 1) return `לפני יום ו-${rem} שעות`;
  return `לפני ${rounded} שעות`;
}

function renderNesherFreshnessBanner(sync, onOrdersPage = false) {
  if (!sync) return "";
  if (!sync.is_stale) {
    return `
      <div style="margin-bottom:14px;display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
        <span class="badge badge-success">
          <span class="dot dot-green"></span>
          <span>המידע מנשר מעודכן (${esc(formatSyncAge(sync.hours_since_sync))})</span>
        </span>
      </div>`;
  }
  const ageText = sync.hours_since_sync !== null ? `עברו כבר ${Math.round(sync.hours_since_sync)} שעות מהעדכון האחרון` : "עדיין לא הועלה דוח הזמנות מנשר";
  return `
    <div class="stale-banner" role="alert">
      <div class="stale-banner-body">
        <span style="color:#d97706;margin-top:2px;flex-shrink:0">${ICONS.alert}</span>
        <div>
          <div class="stale-banner-title">
            המידע מנשר ישן (${esc(ageText)})
            ${tip("המערכת משווה את התעודות מול הקובץ האחרון שהעלית מנשר. אחרי 24 שעות ההזמנות והמחירים בנשר עלולים להשתנות, ולכן חשוב להוריד דוח חדש מנשר ולהעלות אותו כדי לסנכרן מחדש.")}
          </div>
          <div class="stale-banner-desc">
            הוצא עכשיו דוח הזמנות חדש מתוכנת נשר והעלה אותו לכאן — המערכת תעדכן אוטומטית את כל התעודות הפתוחות.
          </div>
        </div>
      </div>
      ${
        !onOrdersPage && hasPerm("can_export_nesher")
          ? `<button class="btn btn-primary btn-sm" onclick="setView('orders')">${ICONS.upload}<span>העלה דוח חדש מנשר ←</span></button>`
          : ""
      }
    </div>`;
}

// --- 1. HOME (v4: 2 Giant Tactile Actions + Clean Card Inbox) ---

async function renderHome(root, seq) {
  const data = await api("/api/dashboard");
  if (seq !== state.renderSeq) return;

  state.dashboard = data;
  syncUserSwitcher(data.current_user, data.users);
  document.getElementById("navGarageName").textContent = data.tenant.name;
  const st = data.stats;

  const firstName = (state.currentUser?.full_name || "שלום").split(" ")[0];
  const demos = [
    { id: "metro_mixed", name: "מטרו מוטור", dot: "#1e3a8a" },
    { id: "avnir_clean", name: "עופר אבניר", dot: "#0f766e" },
    { id: "ofnoit_extra", name: "אופנועית סחר", dot: "#9f1239" },
  ];

  const allDocs = data.recent_documents || [];
  const filteredDocs = allDocs.filter((d) => {
    if (state.homeFilter === "pending") return ["has_exceptions", "needs_review"].includes(d.status);
    if (state.homeFilter === "approved") return d.status === "approved";
    if (state.homeFilter === "completed") return d.status === "exported";
    return true;
  });

  const canScan = hasPerm("can_scan");
  const canNesher = hasPerm("can_export_nesher");

  root.innerHTML = `
    ${renderNesherFreshnessBanner(data.nesher_sync, false)}

    <div class="home-greeting">
      <div>
        <h1>שלום ${esc(firstName)}, מה עושים עכשיו?</h1>
        <p>בוחרים כפתור אחד גדול — המערכת קוראת את הדף, בודקת טעויות ומכינה קובץ לנשר.</p>
      </div>
      ${
        st.approved_ready > 0 && canNesher
          ? `<div style="display:flex;align-items:center;gap:6px"><a class="btn btn-accent" href="/api/exports/approved.csv" onclick="setTimeout(()=>render(), 700)">${ICONS.download}<span>הורד קובץ אחד לנשר (${st.approved_ready})</span></a>${tip("מאחד את כל התעודות שאישרת לקובץ Excel אחד מסודר שאפשר להכניס לנשר.", true)}</div>`
          : ""
      }
    </div>

    <!-- 2 Giant Obvious Tactile Tiles -->
    <section class="big-actions-grid">
      <button class="action-tile action-tile-scan ${!canScan ? "action-tile-disabled" : ""}" id="heroDropZone" ${canScan ? 'onclick="openCameraPicker()"' : "disabled"}>
        <div>
          <span class="tile-kicker">פעולה 1 · צילום דף</span>
          <div class="tile-title">צלם או העלה תעודת משלוח</div>
          <div class="tile-desc">${canScan ? "מצלמים מהטלפון או בוחרים קובץ — המערכת קוראת את כל החלקים לבד" : "למשתמש הזה אין הרשאה לצלם תעודות"}</div>
        </div>
        <span class="tile-art" aria-hidden="true">${ART.scanTile}</span>
      </button>

      <button class="action-tile action-tile-nesher ${!canNesher ? "action-tile-disabled" : ""}" ${canNesher ? "onclick=\"setView('orders')\"" : "disabled"}>
        <div>
          <span class="tile-kicker">הזמנות מנשר · ${st.open_orders} פתוחות</span>
          <div class="tile-title">העלה קובץ הזמנות מנשר</div>
          <div class="tile-desc">${canNesher ? "מעלים קובץ Excel מנשר כדי שהמערכת תבדוק אם המחיר והכמות נכונים" : "למשתמש הזה אין הרשאה להעלות קבצי נשר"}</div>
        </div>
        <span class="tile-art" aria-hidden="true">${ART.nesherTile}</span>
      </button>
    </section>

    <!-- 1-Tap Demo Strip -->
    <section class="quick-demos">
      <span class="quick-demos-lbl">אין דף ביד? נסה תעודה לדוגמה בלחיצה:</span>
      ${demos
        .map(
          (d) => `
        <button class="demo-chip" ${!canScan ? 'disabled style="opacity:0.45;cursor:not-allowed"' : `onclick="runDemoScan('${d.id}')"`}>
          <span class="dot" style="background:${d.dot}"></span>
          <span>${d.name}</span>
        </button>`
        )
        .join("")}
    </section>

    <!-- Simple Pill Tabs + Clean Card Inbox -->
    <div class="inbox-bar">
      <div class="filter-pills" role="tablist">
        <button class="filter-pill ${state.homeFilter === "all" ? "active" : ""}" onclick="setHomeFilter('all')">
          <span>הכול</span><span class="pill-count">${allDocs.length}</span>
        </button>
        <button class="filter-pill ${state.homeFilter === "pending" ? "active" : ""}" onclick="setHomeFilter('pending')">
          <span class="dot dot-red"></span><span>לבדיקה</span><span class="pill-count">${st.pending_review}</span>
        </button>
        <button class="filter-pill ${state.homeFilter === "approved" ? "active" : ""}" onclick="setHomeFilter('approved')">
          <span class="dot dot-orange"></span><span>מוכן לנשר</span><span class="pill-count">${st.approved_ready}</span>
        </button>
        <button class="filter-pill ${state.homeFilter === "completed" ? "active" : ""}" onclick="setHomeFilter('completed')">
          <span class="dot dot-green"></span><span>הסתיים</span><span class="pill-count">${st.completed}</span>
        </button>
      </div>
      <button class="btn btn-sm" onclick="setView('archive')">לארכיון המלא</button>
    </div>

    ${
      filteredDocs.length === 0
        ? `<div class="card card-pad" style="text-align:center;color:var(--ink-muted)">אין תעודות בסטטוס זה כרגע.</div>`
        : `<div class="doc-cards-stack">${filteredDocs.map((d) => renderDocRow(d)).join("")}</div>`
    }
  `;

  // Wire Drag & Drop directly onto the giant orange scan tile
  const dropZone = document.getElementById("heroDropZone");
  if (dropZone && canScan) {
    dropZone.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropZone.classList.add("dragover");
    });
    dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
    dropZone.addEventListener("drop", (e) => {
      e.preventDefault();
      dropZone.classList.remove("dragover");
      const files = Array.from(e.dataTransfer?.files || []);
      if (files.length) addFilesToStaging(files);
    });
  }
}

function setHomeFilter(f) {
  state.homeFilter = f;
  render();
}

function renderDocRow(d) {
  const isPending = ["has_exceptions", "needs_review"].includes(d.status);
  const isApproved = d.status === "approved";
  const tileCls = d.status === "has_exceptions" ? "tile-urgent" : isApproved ? "tile-ready" : "tile-done";
  const btnLabel = isPending ? "בדוק עכשיו ←" : isApproved ? "הורד לנשר ←" : "צפה";
  const btnCls = d.status === "has_exceptions" ? "btn-primary" : isApproved ? "btn-accent" : "";

  return `
    <div class="doc-tile ${tileCls}" onclick="setView('review', '${d.id}')">
      <span class="sup-monogram ${supToneClass(d.extracted_supplier_name)}">${esc(supInitial(d.extracted_supplier_name))}</span>
      <div style="min-width:0">
        <div class="doc-tile-name">${esc(d.extracted_supplier_name || "ספק")}</div>
        <div class="doc-tile-meta">
          ${esc(DOC_TYPE_HE[d.doc_type] || "מסמך")} <span class="ltr">${esc(d.doc_number)}</span>
          &middot; ${esc(d.doc_date)} &middot; ${d.line_count} פריטים${(d.page_count || 1) > 1 ? ` &middot; <strong>${d.page_count} עמודים</strong>` : ""}
        </div>
      </div>
      <div>${docStatusBadge(d)}</div>
      <div class="doc-tile-price">${money(d.calculated_total)}</div>
      <button class="btn btn-sm ${btnCls}" onclick="event.stopPropagation(); setView('review', '${d.id}')">${btnLabel}</button>
    </div>
  `;
}

async function runDemoScan(scenarioId) {
  setLoading(true, "קורא את התעודה...", "מזהה פריטים, כמויות ומחירים ומשווה להזמנה הפתוחה");
  try {
    await new Promise((r) => setTimeout(r, 480));
    const res = await api("/api/documents/scan-demo", {
      method: "POST",
      body: JSON.stringify({ scenario_id: scenarioId }),
    });
    trackEvent("document_demo_scanned", { scenario_id: scenarioId, doc_id: res.id });
    showToast("התעודה נקראה והותאמה להזמנה", "success");
    setView("review", res.id);
  } catch (err) {
    showToast(err.message, "danger");
  } finally {
    setLoading(false);
  }
}

// --- 2. GUIDED 3-STEP REVIEW & HAND-OFF ---

async function renderReview(root, docId, seq) {
  if (!docId) return setView("home");
  const data = await api(`/api/documents/${docId}`);
  if (seq !== state.renderSeq) return;

  const doc = data.document;
  const lines = data.lines;
  const pages = data.pages || [];
  const openOrders = data.open_order_lines;

  if (state.activePageIndex >= pages.length) state.activePageIndex = 0;
  const activePage = pages[state.activePageIndex] || null;
  const totalPages = pages.length || 1;

  const isStep3 = ["approved", "exported"].includes(doc.status);
  const diff = Math.abs(Number(doc.extracted_total || 0) - Number(doc.calculated_total || 0));
  const balanced = diff <= 0.5;

  const exceptionLines = lines.filter((l) => !["matched", "non_inventory"].includes(l.match_status));
  const cleanLines = lines.filter((l) => ["matched", "non_inventory"].includes(l.match_status));

  const paperSrc = activePage ? activePage.url : buildPaperSrc(doc);
  const downloadSrc = activePage ? `${activePage.url}?download=1` : `/api/documents/${doc.id}/original?download=1`;
  const activePageIsPdf = activePage ? activePage.mime_type === "application/pdf" : false;

  const topBarHtml = `
    <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:14px">
      <div style="display:flex;align-items:center;gap:12px">
        <button class="btn btn-sm" onclick="setView('home')">${ICONS.arrowRight}<span>חזרה</span></button>
        <span class="sup-monogram ${supToneClass(doc.extracted_supplier_name)}">${esc(supInitial(doc.extracted_supplier_name))}</span>
        <div>
          <div style="font-size:18px;font-weight:700;line-height:1.2">${esc(doc.extracted_supplier_name || "ספק")}</div>
          <div style="font-size:13px;color:var(--ink-muted)">
            ${esc(DOC_TYPE_HE[doc.doc_type] || "מסמך")} <span class="ltr">${esc(doc.doc_number)}</span> &middot; <span class="ltr" style="white-space:nowrap">${esc(doc.doc_date)}</span>
          </div>
        </div>
      </div>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
        <span id="saveIndicator" style="font-size:12px;color:var(--success);font-weight:600;opacity:0;transition:opacity 0.2s">נשמר</span>
        ${
          isStep3 && hasPerm("can_approve")
            ? `<button class="btn btn-sm" onclick="reopenDoc('${doc.id}')">${ICONS.edit}<span>שנה פרטים</span></button>`
            : ""
        }
        <button class="btn btn-sm" onclick="togglePaper()">${ICONS.file}<span>${state.showPaper ? "הסתר צילום דף" : "הצג צילום דף"}</span></button>
      </div>
    </div>
  `;

  const stepperHtml = `
    <div class="stepper">
      <div class="stepper-track">
        <div class="step-node done"><span class="step-num">${ICONS.check}</span>צילום התעודה</div>
        <span class="step-sep"></span>
        <div class="step-node ${isStep3 ? "done" : "active"}">
          <span class="step-num">${isStep3 ? ICONS.check : "2"}</span>בדיקה ואישור
        </div>
        <span class="step-sep"></span>
        <div class="step-node ${isStep3 ? "active" : ""}">
          <span class="step-num">3</span>העברה לנשר
        </div>
      </div>
      <div>${docStatusBadge(doc, exceptionLines.length)}</div>
    </div>
  `;

  const paperThumbsHtml =
    pages.length > 1
      ? `
        <div class="paper-thumbs" aria-label="עמודי המסמך">
          ${pages
            .map(
              (pg, idx) => `
            <button type="button" class="paper-thumb ${idx === state.activePageIndex ? "active" : ""}" onclick="setActivePage(${idx})">
              ${
                pg.mime_type === "application/pdf"
                  ? `<div class="paper-thumb-pdf">PDF</div>`
                  : `<img src="${esc(pg.url)}" alt="עמוד ${pg.page_number}" loading="lazy" />`
              }
              <span>עמוד ${pg.page_number}</span>
            </button>`
            )
            .join("")}
        </div>`
      : "";

  const paperPanelHtml = state.showPaper
    ? `
      <aside class="paper-panel">
        <div class="paper-head">
          <span id="paperHeadLabel">מסמך מקורי${totalPages > 1 ? ` · עמוד ${state.activePageIndex + 1} מתוך ${totalPages}` : ""}${state.highlightLine ? ` · שורה ${String(state.highlightLine).padStart(2, "0")}` : ""}</span>
          <div style="display:flex;gap:4px;align-items:center">
            ${
              totalPages > 1
                ? `
              <div class="paper-pager">
                <button class="btn btn-sm" onclick="stepActivePage(-1)" ${state.activePageIndex === 0 ? "disabled" : ""} title="עמוד קודם">→</button>
                <span class="paper-page-pill">${state.activePageIndex + 1}/${totalPages}</span>
                <button class="btn btn-sm" onclick="stepActivePage(1)" ${state.activePageIndex >= totalPages - 1 ? "disabled" : ""} title="עמוד הבא">←</button>
              </div>`
                : ""
            }
            <a class="btn btn-sm" href="${esc(downloadSrc)}" title="הורד עמוד מקורי">${ICONS.download}</a>
            ${
              activePageIsPdf
                ? ""
                : `
              <button class="btn btn-sm" onclick="zoomPaper(-15)" title="הקטן">−</button>
              <button class="btn btn-sm" onclick="zoomPaper(15)" title="הגדל">+</button>`
            }
          </div>
        </div>
        ${paperThumbsHtml}
        <div class="paper-body" id="paperBody">
          ${
            activePageIsPdf
              ? `<iframe src="${esc(paperSrc)}" title="תצוגת PDF מקורי" style="width:100%;height:68vh;border:none;border-radius:6px;background:#ffffff"></iframe>`
              : `<img id="paperImg" src="${esc(paperSrc)}" style="width:${state.zoomPct}%" alt="צילום המסמך המקורי" onerror="switchPaperToPdfFrame('${esc(paperSrc)}')" />`
          }
        </div>
      </aside>`
    : "";

  // --- STEP 3: UNIFIED 2-COLUMN HAND-OFF (Zero Broken Axis!) ---
  if (isStep3 && !state.manualChecklist) {
    root.innerHTML = `
      ${topBarHtml}
      ${stepperHtml}

      <div class="workspace-grid ${state.showPaper ? "" : "no-paper"}">
        <div>
          <div class="card card-pad">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:8px">
              <span class="badge badge-success">${ICONS.check}<span>אושר סופית</span></span>
              <span class="num" style="font-size:13px;color:var(--ink-muted)">${lines.length} פריטים &middot; סה"כ <strong style="color:var(--ink)">${money(doc.calculated_total)}</strong></span>
            </div>

            <h2 style="margin:6px 0 4px;font-size:20px">התעודה מוכנה להעברה לנשר</h2>
            <p style="margin:0;color:var(--ink-secondary);font-size:14px">
              בחר איך להעביר את הנתונים המאושרים לתוכנת נשר:
            </p>

            <div class="handoff-grid">
              <a class="handoff-option" href="/api/documents/${doc.id}/export.csv?encoding=utf-8-bom" onclick="setTimeout(()=>render(), 700)">
                <span class="handoff-icon">${ICONS.download}</span>
                <strong style="font-size:15px">הורד קובץ Excel לנשר ${tip("קובץ אקסל מוכן בעברית מסודרת — פותחים באקסל או מעלים ישירות לתוכנת נשר.")}</strong>
                <span style="font-size:13px;color:var(--ink-muted)">נפתח בעברית נקייה ב-Excel ומוכן להכנסה לנשר.</span>
              </a>

              <div class="handoff-option" role="button" tabindex="0" onclick="openManualChecklist()" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();openManualChecklist();}">
                <span class="handoff-icon">${ICONS.list}</span>
                <strong style="font-size:15px">הקלד מהר שורה-שורה ${tip("שימושי אם נשר אצלך לא מקבלת קובץ — מציג רשימה נקייה עם כפתורי 'העתק' וסימון וי על כל חלק שהקלדת.")}</strong>
                <span style="font-size:13px;color:var(--ink-muted)">רשימה מסודרת עם כפתורי העתקה וסימון וי לכל חלק שהוזן.</span>
              </div>
            </div>

            <div style="margin-top:18px;padding-top:14px;border-top:1px solid var(--border);display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">
              <div style="font-size:13px;color:var(--ink-muted)">
                הקובץ נפתח בג׳יבריש בתוכנת נשר? ${tip("בחלק מהמחשבים הישנים נשר דורשת קידוד עברית ישן (Windows-1255). אם הקובץ הרגיל עובד לך — אין צורך ללחוץ כאן.")}
              </div>
              <a class="btn btn-sm" href="/api/documents/${doc.id}/export.csv?encoding=cp1255" onclick="setTimeout(()=>render(), 700)">
                ${ICONS.download}<span>הורד בגרסה הישנה לנשר</span>
              </a>
            </div>
          </div>

          <!-- Compact Receipt Summary -->
          <div class="card">
            <div class="card-header">
              <h3 class="card-title">סיכום פריטים שאושרו</h3>
              <span style="font-size:13px;color:var(--ink-muted)">סה"כ ${money(doc.calculated_total)}</span>
            </div>
            <div class="compact-head">
              <span>#</span>
              <span>פריט ומק"ט</span>
              <span>כמות</span>
              <span>קנייה</span>
              <span>מכירה</span>
              <span style="text-align:left">סה"כ</span>
            </div>
            ${lines
              .map(
                (ln) => `
              <div class="compact-part" style="cursor:default" onmouseenter="highlightPaperLine('${doc.id}', ${ln.line_number})">
                <span class="line-idx">${String(ln.line_number).padStart(2, "0")}</span>
                <div style="min-width:0">
                  <div class="compact-title">${esc(ln.description)}</div>
                  <div class="sku-sub"><span class="ltr">${esc(ln.matched_internal_sku || ln.raw_sku)}</span></div>
                </div>
                <span class="num" style="font-weight:600">${ln.received_qty}</span>
                <span>${money(ln.unit_purchase_price)}</span>
                <span>${money(ln.approved_sale_price)}</span>
                <span style="text-align:left;font-weight:600">${money(ln.line_total)}</span>
              </div>`
              )
              .join("")}
          </div>
        </div>

        ${paperPanelHtml}
      </div>
    `;
    return;
  }

  // --- MANUAL CHECKLIST MODE ---
  if (state.manualChecklist) {
    const doneCount = lines.filter((l) => l.manual_entered_v1).length;
    root.innerHTML = `
      ${topBarHtml}
      <div class="notice notice-warning">
        <div>
          <strong>הזנה מהירה לנשר (שורה אחרי שורה)</strong> — העתק את המק"ט או המחיר וסמן כל פריט שהזנת.
        </div>
        <div style="display:flex;align-items:center;gap:10px">
          <span class="badge badge-neutral">הוזנו ${doneCount} מתוך ${lines.length}</span>
          <button class="btn btn-sm" onclick="closeManualChecklist()">חזרה לאפשרויות</button>
        </div>
      </div>

      <div class="workspace-grid ${state.showPaper ? "" : "no-paper"}">
        <div>
          ${lines
            .map(
              (ln) => `
            <div class="part-card ${ln.manual_entered_v1 ? "is-done" : ""}" onmouseenter="highlightPaperLine('${doc.id}', ${ln.line_number})">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap">
                <label style="display:flex;align-items:center;gap:12px;cursor:pointer;flex:1">
                  <input type="checkbox" style="width:19px;height:19px;accent-color:var(--success-dot)" ${ln.manual_entered_v1 ? "checked" : ""} onchange="toggleCheck('${doc.id}', '${ln.id}', this.checked)" />
                  <span class="line-idx">${String(ln.line_number).padStart(2, "0")}</span>
                  <div>
                    <div class="part-title">${esc(ln.description)}</div>
                    <div class="part-sub">
                      מק"ט: <strong class="ltr" style="color:var(--ink)">${esc(ln.matched_internal_sku || ln.raw_sku)}</strong>
                      &middot; כמות: <strong class="num">${ln.received_qty}</strong>
                      &middot; קנייה: <strong>${money(ln.unit_purchase_price)}</strong>
                      &middot; מכירה: <strong>${money(ln.approved_sale_price)}</strong>
                    </div>
                  </div>
                </label>
                <div style="display:flex;gap:6px;flex-wrap:wrap">
                  <button class="btn btn-sm" onclick="copyVal('${esc(ln.matched_internal_sku || ln.raw_sku)}', 'מק״ט')">${ICONS.copy}<span>מק"ט</span></button>
                  <button class="btn btn-sm" onclick="copyVal('${ln.unit_purchase_price}', 'מחיר קנייה')">${ICONS.copy}<span>קנייה</span></button>
                  <button class="btn btn-sm" onclick="copyVal('${ln.approved_sale_price || 0}', 'מחיר מכירה')">${ICONS.copy}<span>מכירה</span></button>
                </div>
              </div>
            </div>`
            )
            .join("")}
        </div>
        ${paperPanelHtml}
      </div>
    `;
    return;
  }

  // --- STEP 2: PROGRESSIVE DISCLOSURE REVIEW ---
  root.innerHTML = `
    ${topBarHtml}
    ${stepperHtml}
    ${data.nesher_sync?.is_stale ? renderNesherFreshnessBanner(data.nesher_sync, false) : ""}

    ${
      doc.notes
        ? `<div class="notice notice-danger"><div style="display:flex;align-items:center;gap:8px">${ICONS.alert}<span>${esc(doc.notes)}</span></div></div>`
        : ""
    }

    <div class="notice ${exceptionLines.length > 0 ? "notice-warning" : "notice-success"}">
      <div style="display:flex;align-items:center;gap:8px">
        ${exceptionLines.length > 0 ? ICONS.alert : ICONS.check}
        <span>
          ${
            exceptionLines.length > 0
              ? `יש ${exceptionLines.length} ${exceptionLines.length === 1 ? "דבר קטן שצריך" : "דברים קטנים שצריכים"} את המבט שלך למטה. כל השאר תואם להזמנה.`
              : `הכול תואם בול להזמנה! אפשר ללחוץ למטה על "אשר והמשך לנשר".`
          }
        </span>
      </div>
      <span class="badge ${balanced ? "badge-success" : "badge-danger"}">
        ${
          balanced
            ? `הסכום בדף מתאים בול ${tip("בדקנו שסכום כל החלקים + מע\"מ שווה בדיוק לסכום הסופי שכתוב למטה בתעודה.", true)}`
            : `הסכום בדף לא מסתדר (פער ${moneyPlain(diff)}) ${tip("חיבור המחירים לא שווה לסכום הסופי שכתוב בדף — כדאי להציץ בצילום הדף משמאל.", true)}`
        }
      </span>
    </div>

    <div class="workspace-grid ${state.showPaper ? "" : "no-paper"}">
      <div>
        ${
          exceptionLines.length > 0
            ? `
          <div class="group-heading">
            <span>דורשים בדיקה (${exceptionLines.length})</span>
            <span style="font-weight:400;color:var(--ink-muted)">שינויים נשמרים אוטומטית</span>
          </div>
          ${exceptionLines.map((ln) => renderExpandedPartCard(doc, ln, openOrders, false)).join("")}
        `
            : ""
        }

        ${
          cleanLines.length > 0
            ? `
          <details class="matched-collapse" ${exceptionLines.length === 0 ? "open" : ""}>
            <summary>
              <span style="display:inline-flex;align-items:center;gap:8px">${ICONS.check}<span>${cleanLines.length} ${cleanLines.length === 1 ? "פריט תואם בול להזמנה" : "פריטים תואמים בול להזמנה"}</span></span>
              <span style="font-size:12px;font-weight:600;opacity:0.8">לחץ להצגה / עריכה</span>
            </summary>
            <div class="compact-head">
              <span>#</span>
              <span>פריט ומק"ט</span>
              <span>כמות</span>
              <span>קנייה</span>
              <span>מכירה</span>
              <span></span>
            </div>
            ${cleanLines
              .map((ln) =>
                state.expandedLineIds.has(ln.id)
                  ? `<div style="padding:12px;border-top:1px solid var(--border);background:var(--surface-subdued)">${renderExpandedPartCard(doc, ln, openOrders, true)}</div>`
                  : renderCompactMatchedRow(doc, ln)
              )
              .join("")}
          </details>
        `
            : ""
        }

        <!-- Sticky Bottom Approval Bar (Enforces can_approve permission!) -->
        <div class="sticky-confirm">
          <div class="totals-summary">
            <div class="totals-main">סה"כ לתשלום: <span style="color:var(--accent)">${money(doc.calculated_total)}</span></div>
            <div class="totals-sub">
              לפני מע"מ ${money(doc.extracted_subtotal)} &middot; מע"מ (${doc.vat_rate}%) ${money(doc.extracted_vat)}
            </div>
          </div>
          ${
            hasPerm("can_approve")
              ? `<button class="btn btn-primary btn-lg" onclick="approveDoc('${doc.id}')">${ICONS.check}<span>אשר והמשך לנשר</span></button>`
              : `<span class="badge badge-warning">נדרשת הרשאת מנהל לאישור סופי</span>`
          }
        </div>

        <details style="margin-top:16px;color:var(--ink-muted);font-size:13px">
          <summary style="cursor:pointer;font-weight:500">מי נגע בתעודה הזו ומתי (${data.audit_logs.length})</summary>
          <div class="card card-pad" style="margin-top:8px">
            ${data.audit_logs
              .map(
                (a) =>
                  `<div style="padding:6px 0;border-bottom:1px solid var(--border)"><strong>${esc(a.user_name)}:</strong> ${esc(a.summary)}</div>`
              )
              .join("")}
          </div>
        </details>
      </div>

      ${paperPanelHtml}
    </div>
  `;
}

function renderCompactMatchedRow(doc, ln) {
  const tag =
    ln.match_status === "non_inventory"
      ? `<span class="badge badge-neutral" style="margin-right:6px">שירות</span>`
      : "";
  return `
    <div class="compact-part" onclick="toggleExpandLine('${ln.id}')" onmouseenter="highlightPaperLine('${doc.id}', ${ln.line_number})">
      <span class="line-idx">${String(ln.line_number).padStart(2, "0")}</span>
      <div style="min-width:0">
        <div class="compact-title">${esc(ln.description)}${tag}</div>
        <div class="sku-sub"><span class="ltr">${esc(ln.matched_internal_sku || ln.raw_sku)}${ln.matched_order_number ? ` · ${esc(ln.matched_order_number)}` : ""}</span></div>
      </div>
      <span class="num" style="font-weight:600">${ln.received_qty} יח׳</span>
      <span>${money(ln.unit_purchase_price)}</span>
      <span style="font-weight:600">${money(ln.approved_sale_price)}</span>
      <button class="btn btn-ghost btn-sm" ${hasPerm("can_edit_lines") ? `onclick="event.stopPropagation(); toggleExpandLine('${ln.id}')"` : 'disabled style="opacity:0.4"'}>${hasPerm("can_edit_lines") ? "ערוך" : "צפייה"}</button>
    </div>
  `;
}

function renderExpandedPartCard(doc, ln, openOrders, canCollapse) {
  const canEdit = hasPerm("can_edit_lines");
  const disAttr = canEdit ? "" : "disabled";
  const showInputs = canCollapse || state.expandedLineIds.has(ln.id);
  let cls = "";
  let issueHtml = "";

  if (ln.match_status === "price_mismatch") {
    cls = "is-issue";
    const diff = Number(ln.unit_purchase_price) - Number(ln.expected_purchase_price || 0);
    const dir = diff > 0 ? `עלה ב-${moneyPlain(Math.abs(diff))}` : `ירד ב-${moneyPlain(Math.abs(diff))}`;
    issueHtml = `
      <div class="compare-box danger">
        <div class="compare-pills">
          <span>המחיר ${dir} ${tip("המחיר שהספק כתב בתעודה שונה מהמחיר שכתוב בהזמנה שלך בנשר. אם המחיר החדש בסדר — לחץ 'מאשר מחיר חדש'.")}</span>
          <span class="val-chip">בהזמנה: ${money(ln.expected_purchase_price)}</span>
          <span>←</span>
          <span class="val-chip">בתעודה: ${money(ln.unit_purchase_price)}</span>
        </div>
        ${canEdit ? `<button class="btn btn-primary btn-sm" onclick="confirmLineOk('${doc.id}', '${ln.id}')">${ICONS.check}<span>מאשר מחיר חדש</span></button>` : ""}
      </div>`;
  } else if (ln.match_status === "partial_qty") {
    cls = "is-warn";
    issueHtml = `
      <div class="compare-box warning">
        <div class="compare-pills">
          <span>הגיעו פחות חלקים ממה שהזמנו ${tip("הספק שלח רק חלק מהכמות שהזמנת. אם זה בסדר — לחץ 'מאשר כמות'.")}</span>
          <span class="val-chip">הגיעו ${ln.received_qty} מתוך ${ln.ordered_qty}</span>
        </div>
        ${canEdit ? `<button class="btn btn-primary btn-sm" onclick="confirmLineOk('${doc.id}', '${ln.id}')">${ICONS.check}<span>מאשר כמות</span></button>` : ""}
      </div>`;
  } else if (ln.match_status === "qty_mismatch") {
    cls = "is-issue";
    issueHtml = `
      <div class="compare-box danger">
        <div class="compare-pills">
          <span>הגיעו יותר חלקים ממה שהזמנו:</span>
          <span class="val-chip">הגיעו ${ln.received_qty} במקום ${ln.ordered_qty}</span>
        </div>
        ${canEdit ? `<button class="btn btn-primary btn-sm" onclick="confirmLineOk('${doc.id}', '${ln.id}')">${ICONS.check}<span>מאשר כמות</span></button>` : ""}
      </div>`;
  } else if (ln.match_status === "unmatched_sku") {
    cls = "is-issue";
    issueHtml = `
      <div class="compare-box danger" style="flex-direction:column;align-items:stretch">
        <div style="font-weight:700;font-size:14px">
          הספק כתב קוד חדש שלא הכרנו (<span class="ltr">${esc(ln.raw_sku)}</span>) — איזה חלק זה מההזמנה שלך?
          ${tip("לפעמים לספק יש מספר קטלוגי משלו. ברגע שתבחר פעם אחת איזה חלק זה בנשר, המערכת תזכור את זה לתמיד.")}
        </div>
        ${
          canEdit
            ? `
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
            <select class="select" style="flex:1;min-width:200px" id="pick-${ln.id}">
              <option value="">בחר את החלק מההזמנה הפתוחה...</option>
              ${openOrders
                .map(
                  (ol) =>
                    `<option value="${esc(ol.internal_sku)}">${esc(ol.description)} (${esc(ol.internal_sku)})</option>`
                )
                .join("")}
            </select>
            <button class="btn btn-primary btn-sm" onclick="mapUnknownSku('${doc.id}', '${ln.id}')">${ICONS.check}<span>זה החלק – זכור לפעם הבאה</span></button>
          </div>`
            : `<div style="font-size:12px;font-weight:500">המשתמש הזה יכול רק להסתכל — צריך הרשאת עריכה כדי לבחור חלק.</div>`
        }
      </div>`;
  }

  const skuEsc = esc(ln.matched_internal_sku || ln.raw_sku || "");

  return `
    <div class="part-card ${cls}" style="${canCollapse ? "margin-bottom:0" : ""}" onmouseenter="highlightPaperLine('${doc.id}', ${ln.line_number})">
      <div class="part-head">
        <div style="display:flex;align-items:flex-start;gap:10px">
          <span class="line-idx">${String(ln.line_number).padStart(2, "0")}</span>
          <div>
            <div class="part-title">${esc(ln.description)}</div>
            <div class="part-sub">
              מק"ט: <strong class="ltr">${skuEsc}</strong>
              ${ln.matched_order_number ? ` &middot; הזמנה <span class="ltr">${esc(ln.matched_order_number)}</span>` : ""}
              &middot; כמות <strong>${ln.received_qty}</strong> &middot; מכירה <strong>${money(ln.approved_sale_price ?? ln.suggested_sale_price ?? 0)}</strong>
            </div>
          </div>
        </div>
        <button class="btn btn-ghost btn-sm" onclick="toggleExpandLine('${ln.id}')">
          ${showInputs ? "הסתר עריכה" : `${ICONS.edit}<span>ערוך מספרים</span>`}
        </button>
      </div>

      ${issueHtml}

      ${
        showInputs
          ? `
        <div class="fields-row">
          <div class="field">
            <label for="qty-${ln.id}">כמות שהגיעה</label>
            <div class="input-adorn">
              <input type="number" step="any" id="qty-${ln.id}" value="${ln.received_qty}" ${disAttr} onchange="autoSavePart('${doc.id}', '${ln.id}', '${skuEsc}')" />
              <span class="input-unit">יח׳</span>
            </div>
          </div>
          <div class="field">
            <label for="buy-${ln.id}">מחיר קנייה</label>
            <div class="input-adorn">
              <input type="number" step="0.01" id="buy-${ln.id}" value="${ln.unit_purchase_price}" ${disAttr} onchange="autoSavePart('${doc.id}', '${ln.id}', '${skuEsc}')" />
              <span class="input-unit">₪</span>
            </div>
          </div>
          <div class="field">
            <label for="sale-${ln.id}">מחיר מכירה ללקוח</label>
            <div class="input-adorn">
              <input type="number" step="0.01" id="sale-${ln.id}" value="${ln.approved_sale_price ?? ln.suggested_sale_price ?? 0}" ${disAttr} onchange="autoSavePart('${doc.id}', '${ln.id}', '${skuEsc}')" />
              <span class="input-unit">₪</span>
            </div>
          </div>
        </div>`
          : `
        <input type="hidden" id="qty-${ln.id}" value="${ln.received_qty}" />
        <input type="hidden" id="buy-${ln.id}" value="${ln.unit_purchase_price}" />
        <input type="hidden" id="sale-${ln.id}" value="${ln.approved_sale_price ?? ln.suggested_sale_price ?? 0}" />`
      }
    </div>
  `;
}

function buildPaperSrc(doc) {
  const base = doc.preview_image_url || "";
  if (base.endsWith("/preview.svg") && state.highlightLine) {
    return `${base}?highlight=${state.highlightLine}`;
  }
  return base;
}

function highlightPaperLine(docId, lineNo) {
  if (!state.showPaper || state.highlightLine === lineNo) return;
  state.highlightLine = lineNo;
  const img = document.getElementById("paperImg");
  if (img && img.src.includes("/preview.svg")) {
    img.src = `/api/documents/${docId}/preview.svg?highlight=${lineNo}`;
  }
  const head = document.querySelector(".paper-head span");
  if (head) head.textContent = `מסמך מקורי · שורה ${String(lineNo).padStart(2, "0")}`;
}

function switchPaperToPdfFrame(src) {
  const body = document.getElementById("paperBody");
  if (!body) return;
  body.innerHTML = `<iframe src="${esc(src)}" title="תצוגת PDF מקורי" style="width:100%;height:68vh;border:none;border-radius:6px;background:#ffffff"></iframe>`;
}

function toggleExpandLine(lineId) {
  if (state.expandedLineIds.has(lineId)) state.expandedLineIds.delete(lineId);
  else state.expandedLineIds.add(lineId);
  render();
}

function togglePaper() {
  state.showPaper = !state.showPaper;
  render();
}

function zoomPaper(delta) {
  state.zoomPct = Math.max(70, Math.min(200, state.zoomPct + delta));
  const img = document.getElementById("paperImg");
  if (img) img.style.width = `${state.zoomPct}%`;
}

function setActivePage(idx) {
  state.activePageIndex = Math.max(0, idx);
  render();
}

function stepActivePage(delta) {
  state.activePageIndex = Math.max(0, state.activePageIndex + delta);
  render();
}

function openManualChecklist() {
  state.manualChecklist = true;
  trackEvent("manual_checklist_opened", { doc_id: state.activeDocId });
  render();
}

function closeManualChecklist() {
  state.manualChecklist = false;
  render();
}

async function autoSavePart(docId, lineId, sku) {
  try {
    await api(`/api/documents/${docId}/lines/${lineId}`, {
      method: "PATCH",
      body: JSON.stringify({
        matched_internal_sku: sku,
        received_qty: Number(document.getElementById(`qty-${lineId}`).value || 0),
        unit_purchase_price: Number(document.getElementById(`buy-${lineId}`).value || 0),
        approved_sale_price: Number(document.getElementById(`sale-${lineId}`).value || 0),
      }),
    });
    const ind = document.getElementById("saveIndicator");
    if (ind) {
      ind.style.opacity = "1";
      setTimeout(() => {
        if (ind) ind.style.opacity = "0";
      }, 1500);
    }
    await render();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function confirmLineOk(docId, lineId) {
  try {
    await api(`/api/documents/${docId}/lines/${lineId}`, {
      method: "PATCH",
      body: JSON.stringify({
        received_qty: Number(document.getElementById(`qty-${lineId}`).value || 0),
        unit_purchase_price: Number(document.getElementById(`buy-${lineId}`).value || 0),
        approved_sale_price: Number(document.getElementById(`sale-${lineId}`).value || 0),
        match_status: "matched",
      }),
    });
    showToast("הפריט אושר", "success");
    trackEvent("exception_resolved", { type: "price_or_qty", doc_id: docId });
    render();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function mapUnknownSku(docId, lineId) {
  const picked = document.getElementById(`pick-${lineId}`)?.value;
  if (!picked) {
    showToast("בחר קודם פריט מהרשימה", "danger");
    return;
  }
  try {
    await api(`/api/documents/${docId}/lines/${lineId}`, {
      method: "PATCH",
      body: JSON.stringify({
        matched_internal_sku: picked,
        received_qty: Number(document.getElementById(`qty-${lineId}`).value || 0),
        unit_purchase_price: Number(document.getElementById(`buy-${lineId}`).value || 0),
        approved_sale_price: Number(document.getElementById(`sale-${lineId}`).value || 0),
        save_sku_mapping: true,
      }),
    });
    showToast("המק\"ט שויך ונשמר אוטומטית לפעם הבאה", "success");
    trackEvent("exception_resolved", { type: "sku_mapped", doc_id: docId, internal_sku: picked });
    render();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function toggleCheck(docId, lineId, checked) {
  await api(`/api/documents/${docId}/lines/${lineId}`, {
    method: "PATCH",
    body: JSON.stringify({ manual_entered_v1: checked }),
  });
  render();
}

async function approveDoc(docId) {
  try {
    await api(`/api/documents/${docId}/approve`, { method: "POST" });
    trackEvent("document_approved", { doc_id: docId });
    showToast("התעודה אושרה ומוכנה לנשר", "success");
    render();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function reopenDoc(docId) {
  try {
    await api(`/api/documents/${docId}/reopen`, { method: "POST" });
    state.manualChecklist = false;
    showToast("התעודה נפתחה מחדש לעריכה");
    render();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

// --- 3. ORDERS (V1 NESHER FILE IMPORT + COLUMN MAPPING + SWISS-GRID) ---

const ORDER_MAP_FIELDS = [
  ["order_number", "מספר הזמנה *"],
  ["supplier", "שם ספק"],
  ["sku", "מק\"ט פנימי *"],
  ["description", "תיאור פריט"],
  ["qty", "כמות מוזמנת"],
  ["purchase_price", "מחיר קנייה"],
  ["sale_price", "מחיר מכירה"],
];

async function renderOrders(root, seq) {
  const data = await api("/api/orders");
  if (seq !== state.renderSeq) return;

  const draft = state.ordersImportDraft;

  const mapperHtml = draft
    ? `
      <div class="card card-pad" style="border-color:var(--accent-border)">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:8px">
          <div>
            <span class="badge badge-accent">תצוגה מקדימה לפני ייבוא</span>
            <h3 style="margin:6px 0 2px;font-size:17px">${esc(draft.filename)}</h3>
            <div style="font-size:13px;color:var(--ink-muted)">
              מצאנו ${draft.total_rows} שורות בקובץ. בדוק שכל עמודה מחוברת למקום הנכון ולחץ "שמור הזמנות".
              ${tip("כבר זיהינו אוטומטית איפה נמצא מספר ההזמנה, הקוד והמחיר באקסל שלך — רק תעיף מבט שזה נראה נכון.")}
            </div>
          </div>
          <div style="display:flex;gap:8px">
            <button class="btn btn-sm" onclick="cancelOrdersImport()">ביטול</button>
            <button class="btn btn-primary btn-sm" onclick="commitOrdersImport()">${ICONS.check}<span>שמור ${draft.total_rows} שורות במערכת</span></button>
          </div>
        </div>

        <div class="mapper-grid">
          ${ORDER_MAP_FIELDS.map(
            ([key, label]) => `
            <div class="field">
              <label for="map-${key}">${label}</label>
              <select class="select" id="map-${key}" onchange="updateOrderMap('${key}', this.value)">
                <option value="">— ללא —</option>
                ${draft.headers
                  .map((h) => `<option value="${esc(h)}" ${draft.mapping[key] === h ? "selected" : ""}>${esc(h)}</option>`)
                  .join("")}
              </select>
            </div>`
          ).join("")}
        </div>

        <div class="preview-table-wrap">
          <table class="preview-table">
            <thead>
              <tr>${draft.headers.map((h) => `<th>${esc(h)}</th>`).join("")}</tr>
            </thead>
            <tbody>
              ${draft.preview_rows
                .map((r) => `<tr>${draft.headers.map((h) => `<td>${esc(r[h] || "")}</td>`).join("")}</tr>`)
                .join("")}
            </tbody>
          </table>
        </div>
      </div>`
    : `
      <div class="card card-pad">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin-bottom:16px">
          <div>
            <h2 style="margin:0 0 3px;font-size:18px">העלאת קובץ הזמנות מנשר ${tip("מוציאים קובץ Excel מתוכנת נשר עם ההזמנות הפתוחות וגוררים אותו לכאן. ככה המערכת יודעת מה הזמנת ובאיזה מחיר.")}</h2>
            <div style="font-size:14px;color:var(--ink-muted)">מעלים קובץ Excel או CSV מנשר — המערכת קוראת אותו אוטומטית בעברית.</div>
          </div>
          <a class="btn btn-sm" href="/api/orders/sample.csv">${ICONS.download}<span>הורד קובץ דוגמה</span></a>
        </div>

        ${
          hasPerm("can_export_nesher")
            ? `
        <div class="nesher-dropzone" id="ordersDropZone">
          <div style="margin-bottom:10px;color:var(--ink-secondary);font-weight:600">
            גרור לכאן קובץ Excel (.xlsx) או CSV שיוצא מנשר
          </div>
          <label class="btn btn-primary">
            ${ICONS.upload}<span>בחר קובץ הזמנות מנשר</span>
            <input type="file" id="ordersFileInput" accept=".xlsx,.csv,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" style="display:none" />
          </label>
        </div>`
            : `<div class="notice notice-warning" style="margin-bottom:0">מצב צפייה בלבד – נדרשת הרשאת קבצי נשר להעלאת הזמנות.</div>`
        }
      </div>`;

  root.innerHTML = `
    ${renderNesherFreshnessBanner(data.nesher_sync, true)}
    ${mapperHtml}

    <div class="group-heading" style="margin-top:20px">
      <span>הזמנות פתוחות פעילות במערכת (${data.orders.length})</span>
      <span style="font-weight:400;color:var(--ink-muted)">כל תעודת ספק שתצלם מושווית מול ההזמנות האלה</span>
    </div>

    ${data.orders
      .map(
        (o) => `
      <div class="card">
        <div class="card-header">
          <div style="display:flex;align-items:center;gap:10px">
            <span class="sup-monogram ${supToneClass(o.supplier_name)}">${esc(supInitial(o.supplier_name))}</span>
            <div>
              <strong>${esc(o.supplier_name || "ספק")}</strong>
              <span class="badge badge-neutral ltr" style="margin-right:8px">${esc(o.order_number)}</span>
            </div>
          </div>
          <span style="font-size:13px;color:var(--ink-muted)">${esc(o.order_date || "")}</span>
        </div>
        <div class="order-head">
          <span>פריט ומק"ט</span>
          <span style="text-align:left">כמות</span>
          <span style="text-align:left">מחיר קנייה</span>
          <span style="text-align:left">מחיר מכירה</span>
        </div>
        <div>
          ${o.lines
            .map(
              (l) => `
            <div class="order-line-row">
              <div>
                <div style="font-weight:600">${esc(l.description)}</div>
                <div class="sku-sub"><span class="ltr">${esc(l.internal_sku)}</span></div>
              </div>
              <div class="num" style="text-align:left;font-weight:600">${l.ordered_qty} יח׳</div>
              <div style="text-align:left">${money(l.expected_purchase_price)}</div>
              <div style="text-align:left;font-weight:600">${money(l.catalog_sale_price)}</div>
            </div>`
            )
            .join("")}
        </div>
      </div>`
      )
      .join("")}
  `;

  const fileInput = document.getElementById("ordersFileInput");
  const dropZone = document.getElementById("ordersDropZone");
  if (fileInput) {
    fileInput.addEventListener("change", (e) => {
      const f = e.target.files[0];
      if (f) previewOrdersFile(f);
    });
  }
  if (dropZone) {
    dropZone.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropZone.classList.add("dragover");
    });
    dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
    dropZone.addEventListener("drop", (e) => {
      e.preventDefault();
      dropZone.classList.remove("dragover");
      const f = e.dataTransfer?.files?.[0];
      if (f) previewOrdersFile(f);
    });
  }
}

function previewOrdersFile(file) {
  const reader = new FileReader();
  reader.onload = async () => {
    const b64 = String(reader.result).split(",")[1];
    try {
      const res = await api("/api/orders/preview-file", {
        method: "POST",
        body: JSON.stringify({ filename: file.name, file_base64: b64 }),
      });
      state.ordersImportDraft = {
        filename: res.filename,
        file_base64: b64,
        headers: res.headers,
        mapping: res.detected_mapping || {},
        preview_rows: res.preview_rows || [],
        total_rows: res.total_rows || 0,
      };
      render();
    } catch (err) {
      showToast(err.message, "danger");
    }
  };
  reader.readAsDataURL(file);
}

function updateOrderMap(key, colName) {
  if (state.ordersImportDraft) {
    state.ordersImportDraft.mapping[key] = colName;
  }
}

function cancelOrdersImport() {
  state.ordersImportDraft = null;
  render();
}

async function commitOrdersImport() {
  const d = state.ordersImportDraft;
  if (!d) return;
  if (!d.mapping.order_number || !d.mapping.sku) {
    showToast("חובה למפות לפחות מספר הזמנה ומק\"ט פנימי", "danger");
    return;
  }
  try {
    const res = await api("/api/orders/commit-file", {
      method: "POST",
      body: JSON.stringify({
        filename: d.filename,
        file_base64: d.file_base64,
        mapping: d.mapping,
      }),
    });
    state.ordersImportDraft = null;
    trackEvent("nesher_orders_imported", {
      filename: d.filename,
      orders_created: res.orders_created,
      lines_imported: res.lines_imported,
      resynced_docs: res.resynced_docs,
    });
    const syncNote = res.resynced_docs > 0 ? ` ורועננו ${res.resynced_docs} תעודות פתוחות לפי נשר` : "";
    showToast(`סונכרן מנשר! נשמרו ${res.lines_imported} שורות${syncNote}`, "success");
    render();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

// --- 4. ARCHIVE ---

async function renderArchive(root, seq) {
  root.innerHTML = `
    <div class="card card-pad">
      <h2 style="margin:0 0 12px;font-size:18px">ארכיון תעודות</h2>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <input class="input" id="archQ" style="flex:1;min-width:220px" placeholder="חפש לפי ספק, מק״ט, מספר הזמנה או מספר תעודה..." />
        <button class="btn btn-primary" id="archGo">${ICONS.search}<span>חפש</span></button>
      </div>
    </div>
    <div id="archCard"></div>
  `;

  const load = async () => {
    const q = document.getElementById("archQ").value.trim();
    const data = await api(`/api/documents?q=${encodeURIComponent(q)}`);
    if (seq !== state.renderSeq) return;
    const box = document.getElementById("archCard");
    if (data.documents.length === 0) {
      box.innerHTML = `<div class="card-pad" style="text-align:center;color:var(--ink-muted)">לא נמצאו תעודות תואמות</div>`;
      return;
    }
    box.innerHTML = `<div class="doc-cards-stack">${data.documents.map((d) => renderDocRow(d)).join("")}</div>`;
  };

  document.getElementById("archGo").addEventListener("click", load);
  document.getElementById("archQ").addEventListener("keydown", (e) => {
    if (e.key === "Enter") load();
  });
  await load();
}

// --- 5. SETTINGS & PERMISSIONS ---

async function renderSettings(root, seq) {
  const data = await api("/api/settings");
  if (seq !== state.renderSeq) return;
  syncUserSwitcher(data.current_user, data.users);

  const canManageUsers = hasPerm("can_manage_users");
  const canEditPricing = hasPerm("can_edit_pricing");

  root.innerHTML = `
    <!-- Users & Granular Permissions -->
    <div class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">עובדים והרשאות במוסך</h2>
          <div style="font-size:13px;color:var(--ink-muted)">
            קבע לכל עובד בדיוק מה מותר לו לעשות במערכת. אפשר להחליף משתמש פעיל בסרגל העליון כדי לבדוק את ההרשאות בפועל.
          </div>
        </div>
        ${!canManageUsers ? `<span class="badge badge-warning">צפייה בלבד – ניהול הרשאות פתוח למנהל בלבד</span>` : ""}
      </div>

      ${
        canManageUsers
          ? `
        <div class="add-user-row">
          <div class="field">
            <label for="newUserName">שם עובד</label>
            <input class="input" id="newUserName" placeholder="למשל: יוסי מזרחי" />
          </div>
          <div class="field">
            <label for="newUserEmail">אימייל או טלפון</label>
            <input class="input" id="newUserEmail" placeholder="yossi@garage.co.il" />
          </div>
          <div class="field">
            <label for="newUserRole">תפקיד התחלתי</label>
            <select class="select" id="newUserRole">
              <option value="staff">מחסנאי</option>
              <option value="viewer">הנהלת חשבונות (צפייה)</option>
              <option value="admin">מנהל מוסך</option>
            </select>
          </div>
          <button class="btn btn-primary" onclick="createUser()">הוסף עובד</button>
        </div>`
          : ""
      }

      <div>
        ${data.users
          .map((u) => {
            const isPrimaryAdmin = u.id === "00000000-0000-0000-0000-000000000010";
            return `
          <div class="user-perm-card">
            <div class="user-perm-head">
              <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
                <span class="sup-monogram">${esc(supInitial(u.full_name))}</span>
                <div>
                  <strong>${esc(u.full_name)}</strong>
                  <div style="font-size:12px;color:var(--ink-muted)">${esc(u.email)}</div>
                </div>
                <span class="badge ${u.role === "admin" ? "badge-accent" : u.role === "staff" ? "badge-neutral" : "badge-warning"}">${esc(ROLE_LABELS[u.role] || u.role)}</span>
                ${!u.is_active ? `<span class="badge badge-danger">מושבת</span>` : ""}
              </div>

              ${
                canManageUsers && !isPrimaryAdmin
                  ? `
                <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
                  <select class="select" style="width:auto;padding:5px 8px;font-size:13px" onchange="changeUserRole('${u.id}', this.value)">
                    <option value="admin" ${u.role === "admin" ? "selected" : ""}>מנהל מוסך</option>
                    <option value="staff" ${u.role === "staff" ? "selected" : ""}>מחסנאי</option>
                    <option value="viewer" ${u.role === "viewer" ? "selected" : ""}>הנהלת חשבונות</option>
                  </select>
                  <button class="btn btn-sm" onclick="toggleUserActive('${u.id}', ${u.is_active ? "false" : "true"})">
                    ${u.is_active ? "השבת" : "הפעל"}
                  </button>
                  <button class="btn btn-ghost btn-sm" onclick="deleteUser('${u.id}')">מחק</button>
                </div>`
                  : isPrimaryAdmin
                  ? `<span style="font-size:12px;color:var(--ink-muted)">מנהל ראשי</span>`
                  : ""
              }
            </div>

            <div class="perm-grid">
              ${PERM_LABELS.map(([pkey, plabel]) => {
                const checked = Boolean(u.permissions?.[pkey]);
                const disabled = !canManageUsers || (isPrimaryAdmin && pkey === "can_manage_users");
                return `
                  <label class="perm-toggle" style="${disabled ? "opacity:0.7;cursor:default" : ""}">
                    <input type="checkbox" ${checked ? "checked" : ""} ${disabled ? "disabled" : ""} onchange="toggleUserPerm('${u.id}', '${pkey}', this.checked)" />
                    <span>${plabel}</span>
                  </label>`;
              }).join("")}
            </div>
          </div>`;
          })
          .join("")}
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">איך לחשב מחיר מכירה ללקוח? ${tip("כאן קובעים כמה אחוז רווח להוסיף על מחיר הקנייה מהספק ולאיזה מספר לעגל. תמיד אפשר לשנות ידנית בכל תעודה.")}</h2>
          <div style="font-size:13px;color:var(--ink-muted)">המערכת מציעה מחיר מכירה אוטומטי לפי הכללים האלה.</div>
        </div>
        ${!canEditPricing ? `<span class="badge badge-warning">צפייה בלבד</span>` : ""}
      </div>
      <div>
        ${data.pricing_rules
          .map(
            (r) => `
          <div class="settings-row">
            <div><strong>${esc(r.supplier_name || "כל הספקים (ברירת מחדל)")}</strong></div>
            <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
              <label style="font-size:13px;color:var(--ink-secondary)">רווח % <input class="input" style="width:74px;padding:5px 8px;text-align:right" type="number" id="mk-${r.id}" value="${r.markup_pct}" ${!canEditPricing ? "disabled" : ""} /></label>
              <label style="font-size:13px;color:var(--ink-secondary)">עיגול ₪ <input class="input" style="width:66px;padding:5px 8px;text-align:right" type="number" id="rd-${r.id}" value="${r.rounding_step}" ${!canEditPricing ? "disabled" : ""} /></label>
              <label style="font-size:13px;display:inline-flex;align-items:center;gap:5px"><input type="checkbox" id="pc-${r.id}" ${r.preserve_catalog_price ? "checked" : ""} ${!canEditPricing ? "disabled" : ""} /> שמור מחיר נשר</label>
              ${canEditPricing ? `<button class="btn btn-primary btn-sm" onclick="saveRule('${r.id}')">שמור</button>` : ""}
            </div>
          </div>`
          )
          .join("")}
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">קודים של ספקים שהמערכת כבר למדה ${tip("כשהספק כותב קוד אחד בתעודה ובנשר יש לחלק קוד אחר, המערכת זוכרת את הקשר ביניהם כדי שלא תצטרך לתקן שוב.")}</h2>
          <div style="font-size:13px;color:var(--ink-muted)">נשמרים אוטומטית בכל פעם שאתה משייך קוד חדש של ספק לחלק שלך.</div>
        </div>
      </div>
      <div>
        ${data.sku_mappings
          .map(
            (m) => `
          <div class="settings-row">
            <div>
              <strong>${esc(m.supplier_name)}</strong>
              <div style="font-size:13px;color:var(--ink-muted)">
                <span class="ltr">${esc(m.supplier_sku_raw)}</span> ← <strong class="ltr" style="color:var(--ink)">${esc(m.internal_sku)}</strong>
              </div>
            </div>
            ${hasPerm("can_edit_lines") ? `<button class="btn btn-sm" onclick="delMap('${m.id}')">הסר</button>` : ""}
          </div>`
          )
          .join("")}
      </div>
    </div>

    ${
      canManageUsers
        ? `
    <div class="card card-pad" style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">
      <div>
        <div style="font-weight:600;font-size:14px">איפוס נתוני הדגמה לפגישה עם לקוח</div>
        <div style="font-size:13px;color:var(--ink-muted)">מחזיר את המערכת ל-3 תעודות הדגמה נקיות ו-3 משתמשי ברירת מחדל.</div>
      </div>
      <button class="btn btn-sm" onclick="resetDemoData()">${ICONS.refresh}<span>אפס נתוני הדגמה</span></button>
    </div>`
        : ""
    }
  `;
}

async function createUser() {
  const full_name = document.getElementById("newUserName")?.value?.trim();
  const email = document.getElementById("newUserEmail")?.value?.trim();
  const role = document.getElementById("newUserRole")?.value || "staff";
  if (!full_name) return showToast("יש להזין שם עובד", "danger");
  try {
    await api("/api/users", { method: "POST", body: JSON.stringify({ full_name, email, role }) });
    showToast(`נוסף עובד חדש: ${full_name}`, "success");
    render();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function changeUserRole(uid, role) {
  try {
    await api(`/api/users/${uid}`, { method: "PATCH", body: JSON.stringify({ role }) });
    showToast("תפקיד והרשאות ברירת המחדל עודכנו", "success");
    render();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function toggleUserPerm(uid, permKey, value) {
  try {
    await api(`/api/users/${uid}`, { method: "PATCH", body: JSON.stringify({ permissions: { [permKey]: value } }) });
    showToast("ההרשאה עודכנה", "success");
    render();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function toggleUserActive(uid, isActive) {
  try {
    await api(`/api/users/${uid}`, { method: "PATCH", body: JSON.stringify({ is_active: isActive }) });
    showToast(isActive ? "העובד הופעל" : "העובד הושבת", "success");
    render();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function deleteUser(uid) {
  try {
    await api(`/api/users/${uid}`, { method: "DELETE" });
    showToast("העובד הוסר מהמערכת", "success");
    render();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function saveRule(id) {
  await api("/api/pricing-rules", {
    method: "POST",
    body: JSON.stringify({
      id,
      markup_pct: Number(document.getElementById(`mk-${id}`).value),
      rounding_step: Number(document.getElementById(`rd-${id}`).value),
      preserve_catalog_price: document.getElementById(`pc-${id}`).checked,
    }),
  });
  showToast("הכלל נשמר", "success");
}

async function delMap(id) {
  await fetch(`/api/sku-mappings/${id}`, { method: "DELETE" });
  showToast("המיפוי הוסר", "success");
  render();
}

async function resetDemoData() {
  await api("/api/demo/reset", { method: "POST" });
  state.homeFilter = "all";
  showToast("נתוני ההדגמה אופסו בהצלחה", "success");
  setView("home");
}

// --- Global File Upload (Supports Real Camera Photos with Smart Compression + Real PDFs) ---

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error("לא ניתן לקרוא את הקובץ"));
    reader.readAsDataURL(file);
  });
}

async function optimizeImageForUpload(file) {
  const dataUrl = await readFileAsDataUrl(file);
  // Keep PDFs and small images (< 1.2MB) completely untouched
  if (!file.type.startsWith("image/") || file.size < 1_200_000) {
    return { dataUrl, mimeType: file.type || "image/jpeg" };
  }
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      const maxDim = 2000;
      let { width, height } = img;
      if (width > maxDim || height > maxDim) {
        const ratio = Math.min(maxDim / width, maxDim / height);
        width = Math.round(width * ratio);
        height = Math.round(height * ratio);
      }
      const canvas = document.createElement("canvas");
      canvas.width = width;
      canvas.height = height;
      const ctx = canvas.getContext("2d");
      ctx.drawImage(img, 0, 0, width, height);
      resolve({ dataUrl: canvas.toDataURL("image/jpeg", 0.85), mimeType: "image/jpeg" });
    };
    img.onerror = () => resolve({ dataUrl, mimeType: file.type || "image/jpeg" });
    img.src = dataUrl;
  });
}

async function addFilesToStaging(files) {
  if (!files || !files.length) return;
  const maxPages = 12;
  const remaining = maxPages - state.stagedPages.length;
  if (remaining <= 0) {
    showToast(`אפשר להוסיף עד ${maxPages} עמודים בתעודה אחת`, "danger");
    return;
  }
  const toAdd = files.slice(0, remaining);
  if (files.length > remaining) {
    showToast(`נוספו ${remaining} עמודים ראשונים (מקסימום ${maxPages} עמודים לתעודה)`, "danger");
  }
  setLoading(true, "טוען את העמודים...", "מכין את הצילומים לשמירה ופענוח");
  try {
    for (const file of toAdd) {
      const { dataUrl, mimeType } = await optimizeImageForUpload(file);
      state.stagedPages.push({
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        filename: file.name || `page_${state.stagedPages.length + 1}.jpg`,
        mimeType,
        dataUrl,
      });
    }
  } catch (err) {
    showToast(err.message || "שגיאה בקריאת הקובץ", "danger");
  } finally {
    setLoading(false);
  }
  if (state.stagedPages.length) {
    renderCaptureModal();
  }
}

function renderCaptureModal() {
  const overlay = document.getElementById("captureOverlay");
  if (!overlay) return;
  const count = state.stagedPages.length;
  if (count === 0) {
    overlay.classList.add("hidden");
    overlay.innerHTML = "";
    return;
  }
  overlay.classList.remove("hidden");
  const pagesLabel = count === 1 ? "עמוד 1" : `${count} עמודים`;
  overlay.innerHTML = `
    <div class="capture-modal">
      <div class="capture-head">
        <div>
          <h2>העמודים של התעודה ${tip("לתעודה יש יותר מדף אחד? לחץ 'הוסף עוד דף' כדי לצלם או לבחור את הדף הבא. בסוף לחץ 'פעןח תעודה' והמערכת תאחד הכל לתעודה אחת.")}</h2>
          <p>צילמת או בחרת ${pagesLabel}. אפשר להוסיף עוד דפים של אותה תעודה או להתחיל פענוח.</p>
        </div>
        <button type="button" class="btn btn-sm" style="background:#2f3440;border-color:#3e4452;color:#ffffff" onclick="cancelCaptureStaging()" aria-label="סגור">✕</button>
      </div>

      <div class="capture-body">
        <div class="capture-grid">
          ${state.stagedPages
            .map(
              (pg, idx) => `
            <div class="capture-page-card">
              <button type="button" class="capture-remove-btn" onclick="removeStagedPage('${pg.id}')" title="הסר עמוד" aria-label="הסר עמוד ${idx + 1}">✕</button>
              ${
                pg.mimeType === "application/pdf"
                  ? `<div class="capture-page-pdf"><span style="font-size:18px;font-family:'IBM Plex Mono',monospace">PDF</span><span style="overflow:hidden;text-overflow:ellipsis;max-width:100%">${esc(pg.filename)}</span></div>`
                  : `<img class="capture-page-thumb" src="${pg.dataUrl}" alt="עמוד ${idx + 1}" />`
              }
              <div class="capture-page-meta">
                <span>עמוד ${idx + 1}</span>
                <span style="font-size:11px;color:var(--ink-muted);font-weight:500">${pg.mimeType === "application/pdf" ? "PDF" : "תמונה"}</span>
              </div>
            </div>`
            )
            .join("")}

          ${
            count < 12
              ? `
            <button type="button" class="capture-add-tile" onclick="openCameraPicker()">
              <span style="font-size:28px;line-height:1">+</span>
              <span>הוסף עוד דף</span>
              <span style="font-size:11.5px;font-weight:500;opacity:0.85">מצלמה / גלריה / PDF</span>
            </button>`
              : ""
          }
        </div>
      </div>

      <div class="capture-footer">
        <button type="button" class="btn" onclick="cancelCaptureStaging()">ביטול</button>
        <button type="button" class="btn btn-accent btn-lg" onclick="submitStagedPages()">
          ${ICONS.check}<span>פעןח תעודה (${pagesLabel})</span>
        </button>
      </div>
    </div>
  `;
}

function removeStagedPage(pageId) {
  state.stagedPages = state.stagedPages.filter((p) => p.id !== pageId);
  renderCaptureModal();
}

function cancelCaptureStaging() {
  state.stagedPages = [];
  renderCaptureModal();
}

async function submitStagedPages() {
  if (!state.stagedPages.length) return;
  const pagesPayload = state.stagedPages.map((p) => ({
    filename: p.filename,
    mime_type: p.mimeType,
    data_url: p.dataUrl,
  }));
  const count = pagesPayload.length;
  const pagesLabel = count === 1 ? "עמוד 1" : `${count} עמודים`;
  cancelCaptureStaging();
  setLoading(true, `שומר ומפענח תעודה (${pagesLabel})...`, "שומר את כל העמודים המקוריים בארכיון ומאחד פריטים ומחירים");
  try {
    const res = await api("/api/documents/upload", {
      method: "POST",
      body: JSON.stringify({ pages: pagesPayload }),
    });
    if (res.duplicate_file_warning) {
      showToast("התעודה נשמרה — שים לב שזוהה קובץ זהה שכבר הועלה בעבר", "danger");
    } else {
      showToast(
        count > 1
          ? `נשמרו ${count} עמודים והתעודה פוענחה בהצלחה!`
          : "הצילום המקורי נשמר והמסמך פוענח בהצלחה!",
        "success"
      );
    }
    trackEvent("document_real_uploaded", {
      mime_type: res.mime_type,
      page_count: res.page_count || count,
      file_size_kb: Math.round((res.saved_bytes || 0) / 1024),
      duplicate_warning: Boolean(res.duplicate_file_warning),
    });
    setView("review", res.id);
  } catch (err) {
    showToast(err.message, "danger");
  } finally {
    setLoading(false);
  }
}

document.getElementById("globalFileInput").addEventListener("change", (e) => {
  const files = Array.from(e.target.files || []);
  e.target.value = "";
  if (files.length) addFilesToStaging(files);
});

// Close open mobile tooltips when clicking outside
document.addEventListener("click", () => {
  document.querySelectorAll(".tip-wrap.open").forEach((el) => el.classList.remove("open"));
});

// Keyboard shortcut: Esc closes capture modal or returns from review to home
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (state.stagedPages.length) {
      cancelCaptureStaging();
    } else if (state.view === "review") {
      if (state.manualChecklist) closeManualChecklist();
      else setView("home");
    }
  }
});

// --- Google Auth & Boot ---

const GOOGLE_G_SVG = `<svg width="20" height="20" viewBox="0 0 48 48"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/><path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/><path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/></svg>`;

function renderLoginScreen(authInfo) {
  document.getElementById("appShell").classList.add("hidden");
  const screen = document.getElementById("loginScreen");
  screen.classList.remove("hidden");
  trackEvent("login_screen_viewed", { google_enabled: Boolean(authInfo.google_enabled) });

  const demoUsers = authInfo.demo_users || [];
  screen.innerHTML = `
    <div class="login-card">
      <div class="login-head">
        <img src="/logo.svg" width="60" height="60" alt="MotoScan" style="border-radius:15px;display:block;margin:0 auto 12px" />
        <h1>כניסה ל-MotoScan</h1>
        <p>מערכת קליטת תעודות משלוח וחלפים לנשר</p>
      </div>

      <div class="login-body">
        ${
          authInfo.google_enabled
            ? `
          <div id="googleBtnHost" class="google-btn-host"></div>
          <p style="text-align:center;font-size:12.5px;color:var(--ink-muted);margin:0">
            התחבר עם חשבון ה-Google המאושר שלך במוסך.
          </p>`
            : `
          <button type="button" class="google-fake-btn" onclick="showGoogleSetupTip()">
            ${GOOGLE_G_SVG}
            <span>התחבר עם Google</span>
          </button>
          <div id="googleSetupHint" class="hidden" style="margin-top:10px;padding:10px 12px;border-radius:8px;background:var(--accent-bg);border:1px solid var(--accent-border);font-size:12.5px;color:var(--accent-hover)">
            כדי להפעיל כניסת Google אמיתית, הגדר משתנה סביבה <strong class="ltr">GOOGLE_CLIENT_ID</strong> ב-Render. בינתיים אפשר להיכנס בלחיצה למטה במצב הדגמה.
          </div>

          <div class="login-divider"><span>או כניסת הדגמה מהירה לפי תפקיד</span></div>

          <div class="demo-login-list">
            ${demoUsers
              .map(
                (u) => `
              <button type="button" class="demo-login-btn" onclick="demoLogin('${esc(u.id)}')">
                <div>
                  <div style="font-weight:700;font-size:14px">${esc(u.full_name)}</div>
                  <div style="font-size:12px;color:var(--ink-muted)">${esc(ROLE_LABELS[u.role] || u.role)}</div>
                </div>
                <span style="color:var(--accent);font-weight:700;font-size:13px">כניסה ←</span>
              </button>`
              )
              .join("")}
          </div>`
        }
      </div>
    </div>
  `;

  if (authInfo.google_enabled && authInfo.google_client_id) {
    initGoogleSignInButton(authInfo.google_client_id);
  }
}

function showGoogleSetupTip() {
  document.getElementById("googleSetupHint")?.classList.remove("hidden");
}

function initGoogleSignInButton(clientId, retries = 15) {
  if (window.google?.accounts?.id) {
    window.google.accounts.id.initialize({
      client_id: clientId,
      callback: handleGoogleCredentialResponse,
    });
    const host = document.getElementById("googleBtnHost");
    if (host) {
      window.google.accounts.id.renderButton(host, {
        theme: "outline",
        size: "large",
        width: 340,
        text: "signin_with",
        locale: "he",
      });
    }
  } else if (retries > 0) {
    setTimeout(() => initGoogleSignInButton(clientId, retries - 1), 250);
  }
}

async function handleGoogleCredentialResponse(response) {
  try {
    setLoading(true, "מאמת חשבון Google...", "בודק הרשאות מול המוסך");
    const res = await api("/api/auth/google", {
      method: "POST",
      body: JSON.stringify({ credential: response.credential }),
    });
    state.currentUser = res.user;
    state.currentUserId = res.user.id;
    localStorage.setItem("motoscan_user_id", res.user.id);
    identifyAmplitudeUser(res.user);
    trackEvent("user_logged_in", { method: "google", email: res.user.email, role: res.user.role });
    showToast(`ברוך הבא, ${res.user.full_name}`, "success");
    enterAppShell();
  } catch (err) {
    showToast(err.message, "danger");
  } finally {
    setLoading(false);
  }
}

async function demoLogin(userId) {
  try {
    const res = await api("/api/auth/demo-login", {
      method: "POST",
      body: JSON.stringify({ user_id: userId }),
    });
    state.currentUser = res.user;
    state.currentUserId = res.user.id;
    localStorage.setItem("motoscan_user_id", res.user.id);
    identifyAmplitudeUser(res.user);
    trackEvent("user_logged_in", { method: "demo", email: res.user.email, role: res.user.role });
    showToast(`נכנסת בתור ${res.user.full_name}`, "success");
    enterAppShell();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function logoutUser() {
  trackEvent("user_logged_out");
  try {
    await api("/api/auth/logout", { method: "POST" });
  } catch (_) {}
  state.currentUser = null;
  showToast("התנתקת מהמערכת");
  await bootApp();
}

// --- Interactive 4-Step Onboarding Flow ---

const ONBOARDING_SLIDES = [
  {
    tag: "ברוך הבא ל-MotoScan",
    title: "מפסיקים להקליד תעודות משלוח בערב",
    desc: "במקום לשבת שעות ולהעתיק מק״טים, כמויות ומחירים מניירות לתוכנת נשר — מצלמים את התעודה מהטלפון, המערכת בודקת הכול לבד, ותופסת עליות מחיר וטעויות לפני שהן נכנסות למלאי.",
    pills: ["חוסך שעות הקלדה", "תופס עליות מחיר", "שומר כל דף בארכיון"],
    art: `<svg width="42" height="42" viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="24" cy="24" r="16"/><polyline points="16 24 22 30 33 18"/></svg>`,
  },
  {
    tag: "שלב 1 מתוך 3 · הזמנות מנשר",
    title: "מעלים קובץ הזמנות מנשר",
    desc: "מוציאים מתוכנת נשר קובץ Excel או CSV עם ההזמנות הפתוחות וגוררים אותו למערכת. אם עברו יותר מ-24 שעות מהעדכון האחרון, המערכת תזכיר לך לעדכן דוח חדש כדי שההשוואה תמיד תהיה מדויקת.",
    pills: ["תומך ב-Excel ו-CSV", "התראת רענון כל 24 שעות", "סנכרון אוטומטי"],
    art: `<svg width="42" height="42" viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M28 8H14a4 4 0 0 0-4 4v24a4 4 0 0 0 4 4h20a4 4 0 0 0 4-4V18L28 8Z"/><path d="M28 8v10h10"/><path d="M24 32V22"/><polyline points="19 27 24 22 29 27"/></svg>`,
  },
  {
    tag: "שלב 2 מתוך 3 · צילום ובדיקה",
    title: "מצלמים תעודה — ובודקים רק מה שחריג",
    desc: "מצלמים את תעודת המשלוח מהטלפון. כל החלקים שתואמים להזמנה כבר מסומנים בירוק — אתה עובר רק על פער מחיר, כמות חלקית או קוד חדש של ספק (שהמערכת לומדת וזוכרת אוטומטית לפעם הבאה).",
    pills: ["פער מחיר בולט לעין", "לימוד קודי ספקים", "הארת השורה על הצילום"],
    art: `<svg width="42" height="42" viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M8 15V10a2 2 0 0 1 2-2h5"/><path d="M40 15V10a2 2 0 0 0-2-2h-5"/><path d="M8 33v5a2 2 0 0 0 2 2h5"/><path d="M40 33v5a2 2 0 0 1-2 2h-5"/><line x1="10" y1="24" x2="38" y2="24" stroke-width="2.8"/></svg>`,
  },
  {
    tag: "שלב 3 מתוך 3 · העברה לנשר",
    title: "מאשרים ומורידים קובץ מוכן לנשר",
    desc: "בסיום הבדיקה לוחצים אישור ומורידים קובץ Excel מסודר בעברית לנשר — או משתמשים ברשימת ההקלדה המהירה שורה-שורה עם כפתורי העתקה. כל עובד במוסך רואה רק מה שמותר לו לפי ההרשאות שלו.",
    pills: ["קובץ Excel מוכן", "הקלדה מהירה שורה-שורה", "הרשאות לכל עובד"],
    art: `<svg width="42" height="42" viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M38 30v6a4 4 0 0 1-4 4H14a4 4 0 0 1-4-4v-6"/><polyline points="16 20 24 28 32 20"/><line x1="24" y1="28" x2="24" y2="8"/></svg>`,
  },
];

function openOnboarding(stepIndex = 0) {
  state.onboardingStep = Math.max(0, Math.min(ONBOARDING_SLIDES.length - 1, stepIndex));
  const overlay = document.getElementById("onboardingOverlay");
  if (!overlay) return;
  overlay.classList.remove("hidden");
  renderOnboardingSlide();
}

function renderOnboardingSlide() {
  const overlay = document.getElementById("onboardingOverlay");
  const idx = state.onboardingStep;
  const slide = ONBOARDING_SLIDES[idx];
  const isFirst = idx === 0;
  const isLast = idx === ONBOARDING_SLIDES.length - 1;

  const uploadWidgetHtml =
    idx === 1 && hasPerm("can_export_nesher")
      ? state.onboardingSyncResult
        ? `
          <div class="onboard-upload-box onboard-upload-done">
            <div style="display:inline-flex;align-items:center;gap:6px">${ICONS.check}<span>סונכרן בהצלחה מנשר (${esc(state.onboardingSyncResult.filename)})</span></div>
            <div style="font-size:12.5px;font-weight:500;margin-top:4px">
              נשמרו ${state.onboardingSyncResult.lines_imported} שורות והמידע שלך מעודכן עכשיו!
            </div>
          </div>`
        : `
          <div class="onboard-upload-box" id="onboardDropZone">
            <div style="font-size:13.5px;font-weight:600;color:var(--ink);margin-bottom:10px">
              יש לך קובץ הזמנות מנשר? אפשר להעלות ולסנכרן כבר עכשיו:
            </div>
            <div style="display:flex;gap:8px;justify-content:center;flex-wrap:wrap">
              <label class="btn btn-accent btn-sm">
                ${ICONS.upload}<span>העלה קובץ מנשר (Excel / CSV)</span>
                <input type="file" id="onboardOrdersInput" accept=".xlsx,.csv,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" style="display:none" />
              </label>
              <a class="btn btn-sm" href="/api/orders/sample.csv">${ICONS.download}<span>קובץ דוגמה</span></a>
            </div>
          </div>`
      : "";

  overlay.innerHTML = `
    <div class="onboard-card">
      <div class="onboard-stage">
        <div class="onboard-top-row">
          <span class="onboard-step-tag">${esc(slide.tag)}</span>
          <button type="button" class="onboard-skip" onclick="finishOnboarding(false)">דלג</button>
        </div>
        <div class="onboard-art-box" aria-hidden="true">${slide.art}</div>
        <h2>${esc(slide.title)}</h2>
      </div>

      <div class="onboard-body">
        <p class="onboard-desc">${esc(slide.desc)}</p>
        ${uploadWidgetHtml}
        <div class="onboard-highlights">
          ${slide.pills.map((p) => `<span class="onboard-pill"><span class="dot dot-orange"></span>${esc(p)}</span>`).join("")}
        </div>

        <div class="onboard-footer">
          <div class="onboard-dots" aria-label="שלב ${idx + 1} מתוך ${ONBOARDING_SLIDES.length}">
            ${ONBOARDING_SLIDES.map((_, i) => `<span class="onboard-dot ${i === idx ? "active" : ""}"></span>`).join("")}
          </div>
          <div class="onboard-nav-btns">
            ${!isFirst ? `<button type="button" class="btn btn-sm" onclick="stepOnboarding(-1)">→ הקודם</button>` : ""}
            ${
              isLast
                ? `
              ${hasPerm("can_scan") ? `<button type="button" class="btn btn-sm" onclick="finishOnboarding(true)">נסה תעודה לדוגמה</button>` : ""}
              <button type="button" class="btn btn-accent btn-sm" onclick="finishOnboarding(false)">הבנתי – בוא נתחיל!</button>`
                : `<button type="button" class="btn btn-primary btn-sm" onclick="stepOnboarding(1)">הבא ←</button>`
            }
          </div>
        </div>
      </div>
    </div>
  `;

  // Wire live Nesher upload inside Slide 2
  const inp = document.getElementById("onboardOrdersInput");
  const dz = document.getElementById("onboardDropZone");
  if (inp) {
    inp.addEventListener("change", (e) => {
      const f = e.target.files?.[0];
      if (f) uploadNesherInOnboarding(f);
    });
  }
  if (dz) {
    dz.addEventListener("dragover", (e) => {
      e.preventDefault();
      dz.classList.add("dragover");
    });
    dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz.addEventListener("drop", (e) => {
      e.preventDefault();
      dz.classList.remove("dragover");
      const f = e.dataTransfer?.files?.[0];
      if (f) uploadNesherInOnboarding(f);
    });
  }
}

function uploadNesherInOnboarding(file) {
  const reader = new FileReader();
  reader.onload = async () => {
    const b64 = String(reader.result).split(",")[1];
    try {
      const prev = await api("/api/orders/preview-file", {
        method: "POST",
        body: JSON.stringify({ filename: file.name, file_base64: b64 }),
      });
      const mapping = prev.detected_mapping || {};
      if (!mapping.order_number || !mapping.sku) {
        // Fallback to visual column mapper on Orders page if custom column names need manual selection
        state.ordersImportDraft = {
          filename: prev.filename,
          file_base64: b64,
          headers: prev.headers,
          mapping,
          preview_rows: prev.preview_rows || [],
          total_rows: prev.total_rows || 0,
        };
        finishOnboarding(false);
        setView("orders");
        showToast("בחר את עמודות מספר ההזמנה והמק\"ט ולחץ שמור");
        return;
      }
      const res = await api("/api/orders/commit-file", {
        method: "POST",
        body: JSON.stringify({ filename: prev.filename, file_base64: b64, mapping }),
      });
      state.onboardingSyncResult = {
        filename: prev.filename,
        lines_imported: res.lines_imported,
        orders_created: res.orders_created,
        resynced_docs: res.resynced_docs,
      };
      showToast(`סונכרן מנשר! נשמרו ${res.lines_imported} שורות`, "success");
      renderOnboardingSlide();
      render(); // refresh home freshness banner in background
    } catch (err) {
      showToast(err.message, "danger");
    }
  };
  reader.readAsDataURL(file);
}

function stepOnboarding(delta) {
  openOnboarding(state.onboardingStep + delta);
}

function finishOnboarding(runDemoAfter = false) {
  localStorage.setItem("motoscan_onboarded_v1", "1");
  document.getElementById("onboardingOverlay")?.classList.add("hidden");
  trackEvent("onboarding_completed", { ran_demo: runDemoAfter, synced_nesher: Boolean(state.onboardingSyncResult) });
  if (runDemoAfter && hasPerm("can_scan")) {
    runDemoScan("metro_mixed");
  }
}

function enterAppShell() {
  document.getElementById("loginScreen").classList.add("hidden");
  document.getElementById("appShell").classList.remove("hidden");
  // When Google Login is live, hide the demo role switcher dropdown (real session controls user)
  const switcher = document.getElementById("userSwitcher");
  if (switcher) switcher.classList.toggle("hidden", state.googleEnabled);
  setView("home");
  if (!localStorage.getItem("motoscan_onboarded_v1")) {
    setTimeout(() => openOnboarding(0), 250);
  }
}

async function bootApp() {
  try {
    const auth = await api("/api/auth/me");
    state.googleEnabled = Boolean(auth.google_enabled);
    state.googleClientId = auth.google_client_id || "";
    state.amplitudeApiKey = auth.amplitude_api_key || "";
    initAmplitude(state.amplitudeApiKey, auth.user || null);
    if (auth.authenticated && auth.user) {
      state.currentUser = auth.user;
      state.currentUserId = auth.user.id;
      enterAppShell();
    } else {
      renderLoginScreen(auth);
    }
  } catch (err) {
    showToast("שגיאת תקשורת מול השרת", "danger");
  }
}

document.querySelectorAll(".nav-tab[data-view]").forEach((b) => {
  b.addEventListener("click", () => setView(b.dataset.view));
});

document.getElementById("userSwitcher")?.addEventListener("change", async (e) => {
  const newUid = e.target.value;
  await demoLogin(newUid);
});

bootApp();
