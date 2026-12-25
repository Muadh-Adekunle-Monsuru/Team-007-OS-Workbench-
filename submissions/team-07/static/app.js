// OS Workbench dashboard — Team 07
// All views are backed by real backend events (SSE) + periodic state polling.

let state = null;
let eventSource = null;

const $ = (id) => document.getElementById(id);

// ---------------------------------------------------------------- tabs
function switchTab(name) {
  document.querySelectorAll(".tab").forEach((t) =>
    t.classList.toggle("active", t.dataset.tab === name));
  document.querySelectorAll(".tab-panel").forEach((p) =>
    p.classList.toggle("active", p.id === "tab-" + name));
}
document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => switchTab(tab.dataset.tab));
});

// Visualise a test on the Flow tab — every test has its own animation.
function visualizeTest(tid) {
  switchTab("flow");
  if (typeof testFlowSelect === "function") testFlowSelect(tid);
}

// ---------------------------------------------------------------- SSE
function connectSSE() {
  eventSource = new EventSource("/api/events");
  eventSource.addEventListener("hello", (e) => {
    $("connState").textContent = "connected";
    refreshState();
  });
  eventSource.addEventListener("event", (e) => {
    const ev = JSON.parse(e.data);
    appendEventLog(ev);
    refreshState();
  });
  eventSource.onerror = () => {
    $("connState").textContent = "reconnecting…";
  };
}

// ---------------------------------------------------------------- state
async function refreshState() {
  try {
    const res = await fetch("/api/state");
    state = await res.json();
    renderAll();
  } catch (e) { /* ignore */ }
}

function renderAll() {
  if (!state) return;
  const s = state.settings;
  $("stPolicy").textContent = s.policy;
  $("stWorkers").textContent = s.worker_count;
  $("stQueue").textContent = state.queue_size;
  $("stCap").textContent = state.queue_capacity;
  $("stRunning").textContent = state.running_count;
  $("stPeak").textContent = state.peak_running;
  $("setWorkers").value = s.worker_count;
  $("setCapacity").value = s.capacity;
  $("setPolicy").value = s.policy;

  // gate indicator
  if (state.dispatch_paused || state.held_job_id) {
    $("stGateChip").style.display = "";
    $("stGate").textContent = state.held_job_id
      ? "holding " + state.held_job_id
      : "dispatch paused";
  } else {
    $("stGateChip").style.display = "none";
  }

  // settings hint
  const idle = state.queue_size === 0 && state.running_count === 0 && !state.stopping;
  $("applySettings").disabled = !idle;
  $("setHint").textContent = idle ? "" : "waiting for unfinished jobs to finish";

  renderQueue();
  renderWorkers();
  renderHistory();
  renderRejections();
}

function renderQueue() {
  const view = $("queueView");
  view.innerHTML = "";
  const cap = state.queue_capacity;
  $("queueInfo").textContent = `${state.queue_size} waiting / ${cap} capacity`;
  for (let i = 0; i < cap; i++) {
    const slot = document.createElement("div");
    slot.className = "queue-slot";
    const job = state.queue[i];
    if (job) {
      slot.classList.add("filled");
      slot.innerHTML = `<span class="qid">${job.id}</span><span>${job.type} p${job.priority}</span>`;
    }
    view.appendChild(slot);
  }
}

function renderWorkers() {
  const view = $("workerView");
  view.innerHTML = "";
  for (const [wid, info] of Object.entries(state.workers)) {
    const card = document.createElement("div");
    card.className = "worker-card " + info.state;
    card.innerHTML = `<div class="wid">${wid}</div>
      <div class="wstate">${info.state === "busy" ? "running " + info.job_id : "idle (blocked on condition)"}</div>`;
    view.appendChild(card);
  }
}

function renderHistory() {
  const tbody = $("historyTable").querySelector("tbody");
  tbody.innerHTML = "";
  for (const j of state.history.slice().reverse()) {
    const tr = document.createElement("tr");
    const result = j.error ? "ERR: " + j.error : (j.result || "");
    tr.innerHTML = `<td>${j.id}</td><td>${j.type}</td>
      <td class="state-${j.state}">${j.state}</td>
      <td>${j.worker_id || "-"}</td><td>${j.priority}</td>
      <td>${escapeHtml(result)}</td>`;
    tbody.appendChild(tr);
  }
}

function renderRejections() {
  const tbody = $("rejectionTable").querySelector("tbody");
  tbody.innerHTML = "";
  for (const r of state.rejections.slice().reverse()) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${r.id}</td><td>${r.type}</td><td>${r.reason}</td><td>${escapeHtml(r.detail || "")}</td>`;
    tbody.appendChild(tr);
  }
}

function appendEventLog(ev) {
  const log = $("eventLog");
  const line = document.createElement("div");
  line.className = "event-line";
  const t = new Date(ev.ts_wall * 1000).toLocaleTimeString();
  let detail = "";
  if (ev.job_id) detail += " " + ev.job_id;
  if (ev.worker_id) detail += " @" + ev.worker_id;
  if (ev.detail && Object.keys(ev.detail).length) detail += " " + JSON.stringify(ev.detail);
  line.innerHTML = `<span class="seq">${t} #${ev.seq}</span> <span class="type">${ev.type}</span>${escapeHtml(detail)}`;
  log.appendChild(line);
  log.scrollTop = log.scrollHeight;
  while (log.childElementCount > 500) log.removeChild(log.firstChild);
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

// ---------------------------------------------------------------- params
const PARAM_DEFS = {
  WAIT: [{ k: "wait_ms", label: "wait_ms", type: "number", def: 100 }],
  CPU: [{ k: "increments", label: "increments", type: "number", def: 10000 }],
  FILE: [{ k: "text", label: "text", type: "text", def: "OK" }],
  CHILD: [{ k: "a", label: "a", type: "number", def: 7 },
          { k: "b", label: "b", type: "number", def: 5 },
          { k: "force_fail", label: "force fail (exit 2)", type: "checkbox", def: false }],
  RESOURCE: [{ k: "units", label: "units", type: "number", def: 2 },
             { k: "hold_ms", label: "hold_ms", type: "number", def: 0 }],
  MEMORY: [{ k: "mib", label: "mib", type: "number", def: 4 },
           { k: "hold_ms", label: "hold_ms", type: "number", def: 0 }],
  LOCK: [{ k: "order", label: "order", type: "select", def: "A,B", options: ["A,B", "B,A"] },
         { k: "hold_ms", label: "hold_ms", type: "number", def: 50 },
         { k: "force_global_order", label: "force global order", type: "checkbox", def: false },
         { k: "timeout_mode", label: "timeout mode", type: "checkbox", def: false }],
};

function renderParams() {
  const type = $("jobType").value;
  const defs = PARAM_DEFS[type] || [];
  const container = $("paramFields");
  container.innerHTML = "";
  for (const d of defs) {
    const label = document.createElement("label");
    if (d.type === "checkbox") {
      label.style.flexDirection = "row";
      label.style.alignItems = "center";
      const cb = document.createElement("input");
      cb.type = "checkbox"; cb.dataset.k = d.k; cb.checked = d.def;
      label.appendChild(cb);
      label.appendChild(document.createTextNode(" " + d.label));
    } else if (d.type === "select") {
      const sel = document.createElement("select");
      sel.dataset.k = d.k;
      for (const o of d.options) {
        const opt = document.createElement("option");
        opt.value = o; opt.textContent = o;
        if (o === d.def) opt.selected = true;
        sel.appendChild(opt);
      }
      label.appendChild(document.createTextNode(d.label));
      label.appendChild(sel);
    } else {
      const input = document.createElement("input");
      input.type = d.type; input.dataset.k = d.k;
      if (d.type === "number") input.value = d.def;
      else input.value = d.def;
      label.appendChild(document.createTextNode(d.label));
      label.appendChild(input);
    }
    container.appendChild(label);
  }
}
$("jobType").addEventListener("change", renderParams);
renderParams();

// ---------------------------------------------------------------- submit
$("submitJob").addEventListener("click", async () => {
  const type = $("jobType").value;
  const params = {};
  for (const d of PARAM_DEFS[type] || []) {
    const el = document.querySelector(`[data-k="${d.k}"]`);
    if (!el) continue;
    if (d.type === "checkbox") params[d.k] = el.checked;
    else if (d.type === "number") params[d.k] = Number(el.value);
    else if (d.type === "select") params[d.k] = el.value.split(",").map((s) => s.trim());
    else params[d.k] = el.value;
  }
  const priority = Number($("jobPriority").value) || 0;
  const tag = $("jobTag").value.trim() || null;
  const res = await fetch("/api/jobs", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ type, params, priority, client_tag: tag }),
  });
  const out = await res.json();
  $("submitResult").textContent = out.id
    ? `${out.id} ${out.state || out.reason || "accepted"}`
    : JSON.stringify(out);
  refreshState();
});

// ---------------------------------------------------------------- settings
$("applySettings").addEventListener("click", async () => {
  const body = {
    worker_count: Number($("setWorkers").value),
    capacity: Number($("setCapacity").value),
    policy: $("setPolicy").value,
  };
  const res = await fetch("/api/settings", {
    method: "PATCH", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) $("setHint").textContent = (await res.json()).detail || "failed";
  refreshState();
});

// ---------------------------------------------------------------- gates
$("pauseDispatch").addEventListener("click", () => post("/api/gates/pause"));
$("resumeDispatch").addEventListener("click", () => post("/api/gates/resume"));
$("holdJob").addEventListener("click", async () => {
  const id = prompt("Hold which job ID?");
  if (id) await post("/api/gates/hold", { job_id: id });
});
$("releaseJob").addEventListener("click", () => post("/api/gates/release"));
$("gracefulStop").addEventListener("click", async () => {
  await post("/api/shutdown");
  setTimeout(() => post("/api/shutdown/await"), 500);
});
$("resetBtn").addEventListener("click", () => post("/api/reset"));

async function post(url, body) {
  await fetch(url, {
    method: "POST",
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  refreshState();
}

// ---------------------------------------------------------------- test center
async function loadTests() {
  const res = await fetch("/api/tests");
  const tests = await res.json();
  const list = $("testList");
  list.innerHTML = "";
  for (const t of tests) {
    const card = document.createElement("div");
    card.className = "test-card";
    const badge = t.status === true ? '<span class="badge pass">PASS</span>'
      : t.status === false ? '<span class="badge fail">FAIL</span>'
      : '<span class="badge none">—</span>';
    card.innerHTML = `<div><div class="tid">${t.test_id}</div><div class="tdesc">${t.description}</div></div>
      <div>${badge} <button data-tid="${t.test_id}">Run</button> <button data-vis="${t.test_id}" title="Show animation on the Flow tab">&#9654; Flow</button></div>`;
    list.appendChild(card);
  }
  list.querySelectorAll("button[data-tid]").forEach((b) =>
    b.addEventListener("click", () => runTest(b.dataset.tid)));
  list.querySelectorAll("button[data-vis]").forEach((b) =>
    b.addEventListener("click", () => visualizeTest(b.dataset.vis)));
}

async function runTest(tid) {
  const res = await fetch(`/api/tests/${tid}/run`, { method: "POST" });
  const r = await res.json();
  renderResults([r]);
  loadTests();
}

$("runAll").addEventListener("click", async () => {
  $("tcSummary").textContent = "running all…";
  const res = await fetch("/api/tests/run-all", { method: "POST" });
  const out = await res.json();
  renderResults(out.results);
  const passed = out.results.filter((r) => r.pass).length;
  $("tcSummary").textContent = `${passed}/${out.results.length} passed`;
  loadTests();
});

function renderResults(results) {
  const tbody = $("resultsTable").querySelector("tbody");
  for (const r of results) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${r.test_id}</td>
      <td class="state-${r.pass ? "Completed" : "Failed"}">${r.pass ? "PASS" : "FAIL"}</td>
      <td>${escapeHtml(r.expected)}</td>
      <td><code>${escapeHtml(JSON.stringify(r.observed).slice(0, 200))}</code></td>
      <td>${r.trace_ref}</td>`;
    tbody.appendChild(tr);
  }
}

// ---------------------------------------------------------------- export (download + preview)
let modalData = { content: "", filename: "", mime: "" };

async function fetchExport(kind) {
  const url = kind === "csv" ? "/api/export.csv" : "/api/export.json";
  const res = await fetch(url);
  const data = await res.json();
  if (kind === "csv") {
    return { content: data.csv, filename: "export.csv", mime: "text/csv;charset=utf-8" };
  }
  return { content: JSON.stringify(data.results, null, 2), filename: "export.json", mime: "application/json" };
}

function downloadExport(kind) {
  fetchExport(kind).then((d) => {
    const blob = new Blob([d.content], { type: d.mime });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = d.filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(a.href);
  }).catch((e) => { $("tcSummary").textContent = "export failed: " + e; });
}

function openExportPreview(kind) {
  fetchExport(kind).then((d) => {
    modalData = d;
    $("modalTitle").textContent = (kind === "csv" ? "CSV" : "JSON") + " export — preview";
    $("modalContent").textContent = d.content;
    $("modalHint").textContent = d.content.length + " characters";
    $("exportModal").style.display = "flex";
  }).catch((e) => { $("tcSummary").textContent = "preview failed: " + e; });
}

$("exportCsv").addEventListener("click", () => downloadExport("csv"));
$("exportJson").addEventListener("click", () => downloadExport("json"));
$("previewCsv").addEventListener("click", () => openExportPreview("csv"));
$("previewJson").addEventListener("click", () => openExportPreview("json"));
$("modalClose").addEventListener("click", () => { $("exportModal").style.display = "none"; });
$("exportModal").addEventListener("click", (e) => {
  if (e.target === $("exportModal")) $("exportModal").style.display = "none";
});
$("modalDownload").addEventListener("click", () => {
  const blob = new Blob([modalData.content], { type: modalData.mime });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = modalData.filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(a.href);
});
$("modalCopy").addEventListener("click", () => {
  navigator.clipboard.writeText(modalData.content).then(() => {
    $("modalCopy").textContent = "Copied!";
    setTimeout(() => { $("modalCopy").textContent = "Copy"; }, 1200);
  });
});

// ---------------------------------------------------------------- init
let refreshInFlight = false;
async function refreshStateGuarded() {
  if (refreshInFlight) return;
  refreshInFlight = true;
  try { await refreshState(); } finally { refreshInFlight = false; }
}
loadTests();
connectSSE();
setInterval(refreshStateGuarded, 2000); // fallback poll (SSE is primary)
refreshState();

// ---------------------------------------------------------------- theme
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem("osw-theme", theme); } catch (e) { /* ignore */ }
  const btn = $("themeToggle");
  if (btn) {
    // Label shows the mode you will switch TO.
    btn.textContent = theme === "light" ? "🌙 Dark" : "☀️ Light";
    btn.title = theme === "light" ? "Switch to dark theme" : "Switch to light theme";
  }
}
(function initTheme() {
  let saved = null;
  try { saved = localStorage.getItem("osw-theme"); } catch (e) { /* ignore */ }
  const prefersLight = window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches;
  applyTheme(saved || (prefersLight ? "light" : "dark"));
})();
$("themeToggle").addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light");
});