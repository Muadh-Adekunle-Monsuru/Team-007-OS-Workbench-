import { bars, line, number, spark, timeline } from "./charts.js";
import { apply, describe, newRun, resultText, waiting } from "./run.js";

const $ = (id) => document.getElementById(id);

// --- small helpers ----------------------------------------------------------

function h(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

function icon(name) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", "svg"), use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  node.setAttribute("class", "icon"); node.setAttribute("aria-hidden", "true"); use.setAttribute("href", `#i-${name}`);
  node.append(use);
  return node;
}
const pill = (text, kind = "", mark) => h("span", { className: `pill ${kind}` }, mark && icon(mark), text);
const TYPE_ICON = { wait: "clock", cpu: "worker", file: "file", child: "child", locks: "locks", fileio: "fileio" };
const dot = (type) => h("span", { className: `dot type-${type}` }, icon(TYPE_ICON[type]));

function toast(text, bad = false) {
  const note = h("p", { className: bad ? "bad" : "" }, text);
  $("toast").append(note);
  setTimeout(() => note.remove(), bad ? 6000 : 3500);
}

async function api(path, body) {
  const response = await fetch(path, body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await response.json();
  if (!response.ok) throw new Error(data.reason ? `Rejected: ${data.reason}` : data.error);
  return data;
}

const attempt = (action) => async (event) => {
  event?.preventDefault();
  try { await action(event); } catch (problem) { toast(problem instanceof TypeError ? "The server did not answer." : problem.message, true); }
};

function table(columns, rows, empty = "Nothing yet.") {
  if (!rows.length) return h("p", { className: "empty" }, empty);
  const kind = (c) => c.num ? "num" : c.look || "";
  return h("table", {}, h("thead", {}, h("tr", {}, columns.map((c) => h("th", { className: c.num ? "num" : "" }, c.name)))),
    h("tbody", {}, rows.map((row) => h("tr", {}, columns.map((c) => h("td", { className: kind(c) }, c.get(row) ?? "–"))))));
}

const words = (key) => key.replace(/^median_/, "median ").replaceAll("_per_s", "/s").replace(/_(s|ms|mib)$/, " ($1)").replaceAll("_", " ").replace("(mib)", "(MiB)").replace("percent", "%");
function plainTable(rows) {
  return table(Object.keys(rows[0]).map((key) => ({
    name: words(key), num: rows.some((r) => typeof r[key] === "number"),
    get: (r) => key === "trace" ? traceLinks(r[key]) : typeof r[key] === "number" && !key.endsWith("pid") ? number(r[key]) : r[key] === null ? "–" : String(r[key]) })), rows);
}

const STATUS = { passed: ["good", "check"], failed: ["bad", "cross"], running: ["busy", "play"], waiting: ["muted"], "not run": ["muted"], Queued: ["muted"], Running: ["busy", "play"], Completed: ["good", "check"], Failed: ["bad", "cross"] };
const status = (s) => pill(s, ...STATUS[s]);

// --- theme and navigation ---------------------------------------------------

const dark = matchMedia("(prefers-color-scheme: dark)");
function setTheme() {
  const choice = $("theme").value;
  document.documentElement.dataset.theme = choice === "auto" ? (dark.matches ? "dark" : "light") : choice;
}
$("theme").value = localStorage.getItem("study-theme") || "dark";
$("theme").onchange = () => { localStorage.setItem("study-theme", $("theme").value); setTheme(); };
dark.addEventListener("change", setTheme);
setTheme();

const PAGES = { live: ["Overview", "Live dashboard", "Search jobs and events…"], tests: ["Tests", "Test Center", "Search tests…"], bench: ["Tests", "Benchmarks"], compare: ["Tests", "Compare runs"], lab: ["Individual", "E26 lab"] };
let view = "live";
function show(name) {
  view = PAGES[name] ? name : "live";
  for (const section of document.querySelectorAll(".view")) section.hidden = section.id !== view;
  for (const tab of document.querySelectorAll("#tabs button")) tab.dataset.view === view ? tab.setAttribute("aria-current", "page") : tab.removeAttribute("aria-current");
  const [group, page, search] = PAGES[view];
  $("crumb-group").textContent = group; $("crumb-page").textContent = page;
  $("search-box").hidden = !search; $("search").placeholder = search || ""; $("search").value = "";
  if (location.hash.slice(1) !== view) history.replaceState(null, "", `#${view}`);
  scrollTo(0, 0);
  draw();
  if (view === "tests") drawTests();
  if (view === "bench") drawBenchmarks();
  if (view === "compare") loadRuns();
}
$("tabs").onclick = (e) => { const tab = e.target.closest("[data-view]"); if (tab) show(tab.dataset.view); };
$("home").onclick = () => show("live");
$("search").oninput = () => view === "tests" ? drawTests() : draw();

// The menu folds by itself on narrow windows, until someone uses the button.
function foldMenu() {
  const choice = localStorage.getItem("os-menu"), mini = innerWidth > 700 && (choice ? choice === "mini" : innerWidth < 1280);
  document.querySelector(".shell").classList.toggle("mini", mini);
  $("side-toggle").ariaLabel = mini ? "Expand menu" : "Collapse menu";
  for (const tab of document.querySelectorAll("#tabs button")) tab.title = mini ? PAGES[tab.dataset.view][1] : "";
}
$("side-toggle").onclick = () => { localStorage.setItem("os-menu", document.querySelector(".shell").classList.contains("mini") ? "full" : "mini"); foldMenu(); dispatchEvent(new Event("resize")); };
foldMenu();
addEventListener("hashchange", () => show(location.hash.slice(1)));

// --- live view --------------------------------------------------------------

let run = null, clock = 0, tests = [], busy = null, server = null, pendingDraw = 0, pressed = 0, tablesDue = false;
const now = () => performance.now() - clock;       // the run's own clock, as seen from here
const unfinished = () => run && [...run.jobs.values()].some((j) => j.state === "Queued" || j.state === "Running");

function draw(tables = true) {
  tablesDue ||= tables;
  if (pendingDraw || pressed) return;
  pendingDraw = setTimeout(() => {
    pendingDraw = 0;
    if (!run || pressed) return;
    const focused = document.activeElement?.dataset.key;
    drawTicker();
    if (view === "live") { drawLive(); if (tablesDue) drawTables(); tablesDue = false; }
    if (focused && document.activeElement === document.body) document.querySelector(`[data-key="${focused}"]`)?.focus();
  }, 40);
}
// Drawing replaces the buttons, so it waits while one is pressed, for a second at most. Otherwise a click could be lost.
const release = () => { if (!pressed) return; clearTimeout(pressed); pressed = 0; draw(false); };
addEventListener("pointerdown", (e) => { if (e.target.closest("button")) { clearTimeout(pressed); pressed = setTimeout(release, 1000); } }, true);
for (const end of ["pointerup", "pointercancel"]) addEventListener(end, () => setTimeout(release), true);
// Between events only the running times change, so the tables stay as they are.
setInterval(() => { if (view === "live" && run && [...run.workers.values()].some((w) => w.job)) draw(false); }, 120);

const units = (n) => `${n} ${n === 1 ? run.settings.budget_unit.replace(/s$/, "") : run.settings.budget_unit}`;
function chip(job, text, end, kind = "") {
  return h("div", { className: "chip", title: `${job.id}: ${job.type}, priority ${job.priority}${job.units ? `, ${units(job.units)}` : ""}` }, dot(job.type), h("b", {}, job.name), h("span", {}, text), end ? h("span", { className: `end ${kind}` }, end) : null);
}

// A button that keeps the keyboard focus when it is drawn again.
function key(name, props, ...content) { const button = h("button", props, ...content); button.dataset.key = name; return button; }

function drawTicker() {
  const s = run.settings, n = run.count;
  const items = [["queue", "Queue", s ? `${n.waiting} / ${s.capacity}` : "–", "orange"], ["worker", "Running", s ? `${n.running} / ${s.workers}` : "–", "blue"], ["done", "Finished", n.finished, "teal"], ["cross", "Rejected", run.rejections.length],
    ["locks", "Budget in use", s ? `${run.used} / ${units(s.budget)}` : "–"], ...(server ? [["bench", "Server CPU", `${server.cpu_percent.toFixed(0)}%`], ["fileio", "Memory", `${server.rss_mib.toFixed(0)} MiB`]] : [])];
  $("ticker").replaceChildren(...items.map(([mark, name, value, tone]) => h("div", {}, h("span", {}, Object.assign(h("span", { className: "dot" }, icon(mark)), { style: tone ? `--c: var(--${tone})` : "--c: var(--nav-2); color: var(--ink-2)" }), name), h("b", {}, value))));
}

function drawLive() {
  const s = run.settings, queue = waiting(run), jobs = [...run.jobs.values()], ended = jobs.filter((j) => j.finished !== undefined).sort((a, b) => b.finished - a.finished);
  const live = Boolean(s) && !busy, n = run.count, failed = ended.filter((j) => j.state === "Failed").length;
  const state = !s ? "isolated experiment" : run.state === "accepting" ? (run.open ? "accepting jobs" : "dispatch held") : run.state;
  $("run-status").replaceChildren(h("span", {}, "Run ", h("b", {}, run.meta.run_id), `, ${state}`));
  $("run-head").replaceChildren(...(s ? [key("gate", { disabled: !live || run.state === "stopped", onclick: attempt(() => api("/api/gate", { open: !run.open })) }, icon(run.open ? "hold" : "play"), run.open ? "Hold dispatch" : "Release dispatch"),
    key("stop", { disabled: !live || run.state !== "accepting", onclick: attempt(() => api("/api/stop", { stop: true })) }, icon("stop"), "Graceful stop")] : []));

  const test = tests.find((t) => t.id === run.meta.test_id);
  $("verdict").replaceChildren(...(test ? [h("div", { className: "verdict" }, h("b", {}, `${test.id} ${test.title}`), status(test.status), h("span", {}, test.expected),
    test.result && test.status !== "running" ? h("button", { onclick: () => openTest(test.id) }, "Show checks") : null)] : []));

  const last = jobs.some((j) => j.state === "Running" || j.state === "Queued") ? now() : Math.max(0, ...Object.values(run.series).map((p) => p.at(-1)?.[0] ?? 0));
  for (const [id, key] of [["queue", "waiting"], ["workers", "running"], ["done", "finished"]]) spark($(`${id}-spark`), run.series[key], key, last);

  $("queue-policy").textContent = !s ? "Not used" : s.policy === "priority" ? "Priority order" : "Arrival order";
  $("queue-number").textContent = s ? `${queue.length} / ${s.capacity}` : "–";
  $("queue-pills").replaceChildren(!s ? pill("not used", "muted") : run.state === "stopped" ? pill("closed", "muted") : run.state === "draining" ? pill("draining", "busy") : run.open ? pill("dispatch open", "good") : pill("dispatch held", "busy", "hold"));
  $("queue").replaceChildren(...(s && s.capacity <= 40 ? [h("div", { className: "pips", title: `${queue.length} of ${s.capacity} slots taken` }, Array.from({ length: s.capacity }, (_, i) => h("i", { className: i < queue.length ? "on" : "" })))] : []),
    ...queue.map((j) => chip(j, `priority ${j.priority}${j.units ? `, ${units(j.units)}` : ""}`)));

  $("workers-number").textContent = s ? `${n.running} / ${s.workers}` : "–";
  $("workers-pills").replaceChildren(!s ? pill("own threads", "muted") : run.state === "stopped" ? pill("all joined", "muted") : n.running ? pill(`${n.running} busy`, "good", "play") : pill("idle, blocked", "muted"));
  $("workers").replaceChildren(...(s ? [...run.workers].map(([name, w]) => h("div", { className: "lane" }, h("b", {}, name),
    w.job ? chip(w.job, w.job.type, w.job.held ? key(w.job.id, { className: "small", disabled: !live, onclick: attempt(() => api("/api/release", { job_id: w.job.id })) }, "Release") : `${Math.max(0, Math.round(now() - w.job.started))} ms`)
      : h("div", { className: "idle" }, run.state === "stopped" ? "joined" : "idle"))) : [h("p", { className: "empty" }, "This experiment uses its own threads, outside the service. See the event log.")]));

  $("done-number").textContent = `${ended.length}`;
  $("done-pills").replaceChildren(pill(`${ended.length - failed} completed`, ...(ended.length > failed ? ["good", "check"] : ["muted"])), ...(failed ? [pill(`${failed} failed`, "bad", "cross")] : []));
  $("done").replaceChildren(...(ended.length ? ended.slice(0, 30).map((j) => chip(j, resultText(j), icon(j.state === "Failed" ? "cross" : "check"), j.state === "Failed" ? "bad" : "good")) : [h("p", { className: "empty" }, "No job has finished yet.")]));

  const types = [...new Set(jobs.map((j) => j.type))];
  $("legend").replaceChildren(...types.map((t) => h("span", { className: `type-${t}` }, t)), failed ? "Outlined in red: failed" : "");
  timeline($("timeline"), run, now());

  $("settings-note").textContent = busy ? `The ${busy} is running.` : unfinished() ? "Settings can change when no job is waiting or running." : "Starts with an empty queue, a zero counter and a new event log.";
  $("settings-form").querySelector("button").disabled = Boolean(busy) || unfinished();
  for (const b of $("job-form").querySelectorAll("button")) b.disabled = Boolean(busy) || !s || run.state === "stopped";
  $("quick-test").querySelector("button").disabled = Boolean(busy) || unfinished();
}

function drawTables() {
  const jobs = [...run.jobs.values()], t = (v) => v === undefined ? "–" : v.toFixed(1), wanted = $("search").value.trim().toLowerCase();
  const match = (list, text) => list.filter((x) => !wanted || text(x).toLowerCase().includes(wanted)).toReversed(), count = (shown, all) => shown === all ? `${all}` : `${shown} of ${all}`;
  const history = match(jobs, (j) => `${j.id} ${j.name} ${j.type} ${j.state} ${j.worker || ""} ${resultText(j)}`), rejected = match(run.rejections, (r) => `${r.tag || ""} ${r.type} ${r.reason}`);
  $("history-count").textContent = `${count(history.length, jobs.length)} accepted`;
  $("history").replaceChildren(table([
    { name: "Job", get: (j) => h("div", { className: "chip" }, dot(j.type), h("b", {}, j.name), h("span", {}, j.type)) }, { name: "State", get: (j) => status(j.state) }, { name: "Worker", get: (j) => j.worker }, { name: "Priority", num: true, get: (j) => j.priority },
    { name: "Submitted (ms)", num: true, get: (j) => t(j.queued) }, { name: "Started (ms)", num: true, get: (j) => t(j.started) }, { name: "Finished (ms)", num: true, get: (j) => t(j.finished) },
    { name: "Result or error", look: "text", get: resultText }, { name: "Parameters", look: "code", get: (j) => JSON.stringify(j.params) }, { name: "Job ID", look: "code", get: (j) => j.id }], history, wanted ? "No job matches the search." : "No job accepted in this run yet."));

  $("rejected-count").textContent = `${count(rejected.length, run.rejections.length)} rejected`;
  $("rejected").replaceChildren(table([{ name: "Request", get: (r) => h("div", { className: "chip" }, TYPE_ICON[r.type] ? dot(r.type) : null, h("b", {}, r.tag || "no label"), h("span", {}, r.type)) }, { name: "Reason", get: (r) => r.reason }, { name: "Time (ms)", num: true, get: (r) => t(r.t) },
    { name: "Parameters", look: "code", get: (r) => JSON.stringify(r.params) }], rejected, wanted ? "No rejected request matches the search." : "No request was rejected in this run."));
  $("log-count").textContent = `${run.events.length} events${run.events.length > 250 ? ", latest 250 shown" : ""}`;
  $("log").replaceChildren(eventTable(run.events.toReversed(), wanted, 250));
}

function eventTable(events, filter, limit = Infinity) {
  const wanted = filter.trim().toLowerCase(), names = new Map(events.filter((e) => e.event === "job.queued").map((e) => [e.job_id, e.data.tag]));
  const rows = events.map((e) => ({ e, text: describe(e), who: [e.job_id && (names.get(e.job_id) || e.job_id.split("-").pop()), e.worker_id].filter(Boolean).join(" on ") }))
    .filter((r) => !wanted || `${r.e.event} ${r.who} ${r.text}`.toLowerCase().includes(wanted));
  return table([{ name: "#", num: true, get: (r) => r.e.seq }, { name: "Time (ms)", num: true, get: (r) => r.e.t_ms.toFixed(1) }, { name: "Event", look: "soft", get: (r) => r.e.event },
    { name: "Job, worker", get: (r) => r.who }, { name: "What happened", get: (r) => r.text }], rows.slice(0, limit), wanted ? "No event matches the filter." : "No events yet.");
}

// --- live view: forms -------------------------------------------------------

const PARAMS = {
  wait: [["ms", "Milliseconds", 1000]], cpu: [["increments", "Increments", 10000]], file: [["text", "Text", "OK"]],
  child: [["numbers", "Numbers", "7, 5"], ["exit_code", "Exit code", 0]],
  locks: [["order", "Requested order", ["AB", "BA"]], ["hold_ms", "Hold (ms)", 50]], fileio: [["cycles", "Cycles", 12], ["size", "Bytes per cycle", 4096]],
};
const form = $("job-form").elements;
function drawParams() {
  $("params").replaceChildren(...PARAMS[form.type.value].map(([key, name, value]) => h("label", {}, name + " ",
    Array.isArray(value) ? Object.assign(h("select", {}, value.map((v) => h("option", {}, v))), { name: "p_" + key }) : h("input", { name: "p_" + key, value, type: typeof value === "number" ? "number" : "text" }))));
}
form.type.onchange = drawParams;
drawParams();

function readParams() {
  return Object.fromEntries(PARAMS[form.type.value].map(([key, , value]) => {
    const text = form["p_" + key].value;
    return [key, key === "numbers" ? text.split(",").map((n) => Number(n.trim())) : typeof value === "number" ? Number(text) : text];
  }));
}
$("job-form").onsubmit = attempt(async () => {
  const request = { type: form.type.value, params: readParams(), priority: Number(form.priority.value), units: Number(form.units.value), tag: form.tag.value || null, hold: form.hold.checked };
  const copies = Number(form.copies.value), refused = [];
  for (let n = 1; n <= copies; n++) {
    try { await api("/api/jobs", { ...request, tag: request.tag && copies > 1 ? `${request.tag}${n}` : request.tag }); } catch (problem) { refused.push(problem); }
  }
  if (refused.length === 1) throw refused[0];
  if (refused.length) throw new Error(`${refused.length} of ${copies} requests were not accepted. ${refused[0].message}`);
});

$("batch").onclick = attempt(async () => {
  const batch = await api("/api/sample-batch");
  await api("/api/gate", { open: false });
  try {
    for (const request of batch) await api("/api/jobs", request);
  } finally { await api("/api/gate", { open: true }); }
});

const settings = $("settings-form").elements;
function fillSettings(s) { for (const key of ["workers", "capacity", "policy", "budget"]) settings[key].value = s[key]; }
$("settings-form").onsubmit = attempt(() => api("/api/settings", { workers: Number(settings.workers.value), capacity: Number(settings.capacity.value), policy: settings.policy.value, budget: Number(settings.budget.value) }));
$("quick-test").onsubmit = attempt((e) => api("/api/tests/run", { tests: [e.target.elements.test.value] }));

// --- trace window -----------------------------------------------------------

let traceEvents = [];
function traceLinks(reference) {
  return h("span", { className: "row" }, reference.split("; ").filter(Boolean).map((ref) => h("button", { type: "button", className: "trace-link", onclick: attempt(() => openTrace(ref)) }, ref)));
}
async function openTrace(ref) {
  const [id, range] = ref.split("#"), [first, last] = (range || "1-").split("-").map(Number);
  const all = (await api(`/api/runs/${id}`)).events;
  traceEvents = all.filter((e) => e.seq >= first && (!last || e.seq <= last));
  $("trace-title").textContent = `Trace ${ref}`;
  $("trace-filter").value = "";
  drawTrace();
  $("trace-dialog").showModal();
}
const drawTrace = () => $("trace-body").replaceChildren(eventTable(traceEvents, $("trace-filter").value));
$("trace-filter").oninput = drawTrace;
$("trace-close").onclick = () => $("trace-dialog").close();

// --- Test Center ------------------------------------------------------------

const opened = new Set(), GROUP_MARK = [["queue", "orange"], ["locks", "blue"], ["lab", "teal"]];
let group = "T01-T25";
const observed = (o) => Object.entries(o).map(([k, v]) => `${words(k)}: ${Array.isArray(v) ? v.join(", ") : v !== null && typeof v === "object" ? JSON.stringify(v) : v}`);

async function loadTests() {
  const data = await api("/api/tests");
  tests = data.tests; busy = data.busy;
  if (!$("quick-test").elements.test.options.length) $("quick-test").elements.test.append(...tests.map((t) => h("option", { value: t.id }, `${t.id} ${t.title}`)));
  drawTests(); draw();
  if (view === "bench" && !busy) drawBenchmarks();
}

function drawTests() {
  const count = (s) => tests.filter((t) => t.status === s).length, active = tests.find((t) => t.status === "running"), failed = count("failed"), done = tests.filter((t) => t.result).map((t) => t.result.finished_utc).sort().at(-1);
  const day = done && new Date(done).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
  $("hello-title").replaceChildren(`${count("passed")} of ${tests.length}`, h("br"), "tests passed");
  $("hello-note").textContent = `Last run: ${day || "never"}`;
  $("tests-badge").hidden = !failed; $("tests-badge").textContent = failed; $("tests-badge").className = "badge bad";
  $("tests-status").replaceChildren(h("span", {}, active ? "Running " : "Last run: ", h("b", {}, active ? `${active.id}, ${count("waiting")} to go` : done ? `${day}, ${new Date(done).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}` : "never")));
  $("tests-summary").textContent = `${count("passed")} passed, ${failed} failed, ${count("not run")} not run`;

  const ids = range(...group.split("-")), wanted = $("search").value.trim().toLowerCase(), groups = [...new Set(tests.map((t) => t.group))];
  const shown = tests.filter((t) => ids.includes(t.id) && (view !== "tests" || !wanted || `${t.id} ${t.title} ${t.action} ${t.expected}`.toLowerCase().includes(wanted)));
  for (const b of $("segments").children) b.ariaPressed = String(b.dataset.group === group);
  $("run-all").disabled = Boolean(busy); $("run-all").textContent = group === "T01-T25" ? "Run all 25 tests" : `Run these ${ids.length} tests`; $("evidence").disabled = Boolean(busy);
  $("test-list").replaceChildren(h("div", { className: "test-row header" }, h("span", {}, "No"), h("span", {}, "Test"), h("span", {}, "Result"), h("span", { className: "h-seen" }, "Observed"), h("span", { className: "time h-time" }, "Time"), h("span")),
    ...(shown.length ? shown.map((t) => testRow(t, GROUP_MARK[groups.indexOf(t.group)])) : [h("p", { className: "empty" }, "No test matches the search.")]));
}

function testRow(t, [mark, tone]) {
  const r = t.result, open = opened.has(t.id);
  return h("article", { className: "test", id: `row-${t.id}` }, h("div", { className: "test-row" }, h("span", { className: "no" }, t.id),
    Object.assign(h("button", { className: "name", onclick: () => { open ? opened.delete(t.id) : opened.add(t.id); drawTests(); } }, Object.assign(h("span", { className: "dot", title: t.group }, icon(mark)), { style: `--c: var(--${tone})` }), t.title), { ariaExpanded: String(open) }),
    h("span", {}, status(t.status)), h("span", { className: "seen" }, r ? r.error || observed(r.observed).join("; ") : t.action), h("span", { className: "time" }, r ? `${r.duration_s} s` : ""),
    h("button", { className: "small", disabled: Boolean(busy), onclick: attempt(() => api("/api/tests/run", { tests: [t.id] })) }, "Run")), open ? testDetail(t) : null);
}

function testDetail(t) {
  const r = t.result, item = (name, ...value) => [h("dt", {}, name), h("dd", {}, ...value)];
  return h("div", { className: "detail" }, h("dl", {}, item("Action", t.action), item("Pass condition", t.expected), item("Input", t.inputs),
    ...(r ? [...item("Settings", `${r.settings.workers} worker${r.settings.workers === 1 ? "" : "s"} unless varied, ${r.settings.capacity} slots, ${r.settings.policy}, budget ${r.settings.budget} ${r.settings.budget_unit}`), ...item("Observed", ...observed(r.observed).map((o) => h("div", {}, o))),
      ...item("Trace", traceLinks(r.trace_reference)), ...item("Finished", new Date(r.finished_utc).toLocaleString("en-GB"))] : [])),
    r?.error ? h("p", { className: "error" }, r.error) : null,
    r ? [h("h3", {}, "Checks"), h("ul", { className: "checks" }, r.checks.map((c) => h("li", { className: c.ok ? "" : "bad" }, icon(c.ok ? "check" : "cross"), h("span", {}, c.ok ? "" : "Failed: ", c.name, " ", h("small", {}, c.detail)))))] : null,
    r?.interpretation ? [h("h3", {}, "What it shows"), h("p", { className: "prose" }, r.interpretation)] : null,
    r ? Object.entries(r.tables).map(([name, rows]) => rows.length ? [h("h3", {}, words(name)[0].toUpperCase() + words(name).slice(1)), h("div", { className: "table-box" }, plainTable(rows))] : null).flat() : null);
}

function openTest(id) { opened.add(id); group = "T01-T25"; show("tests"); $(`row-${id}`).scrollIntoView({ block: "center" }); }
const range = (from, to) => tests.map((t) => t.id).filter((id) => id >= from && id <= to);
$("run-all").onclick = attempt(() => api("/api/tests/run", { tests: range(...group.split("-")) }));
for (const b of $("segments").children) b.onclick = () => { group = b.dataset.group; drawTests(); };
$("evidence").onclick = attempt(async () => { const r = await api("/api/evidence", { save: true }); toast(`Saved ${r.files} files to the ${r.folder} folder.`); });

// --- benchmarks -------------------------------------------------------------

const BLUE = "var(--wait)", ORANGE = "var(--cpu)", MEASURE = "var(--measure)";
function drawBenchmarks() {
  const result = (id) => tests.find((t) => t.id === id)?.result, blocks = [], later = [];
  const chart = (title, render) => { const box = h("div"); later.push(() => render(box)); return h("div", { className: "panel chart" }, h("h3", {}, title), box); };
  const block = (id, title, make) => {
    const r = result(id);
    blocks.push(h("section", { className: "bench-block" }, h("h2", {}, `${id} ${title}`), ...(r && !r.error ? make(r) : [h("p", { className: "empty" }, "Not measured yet."),
      h("button", { disabled: Boolean(busy), onclick: attempt(() => api("/api/tests/run", { tests: [id] })) }, `Run ${id}`)])));
  };
  const numbers = (r, names) => names.map((name) => h("details", {}, h("summary", {}, words(name)[0].toUpperCase() + words(name).slice(1)), h("div", { className: "table-box" }, plainTable(r.tables[name]))));
  const scaling = (r) => [h("p", { className: "prose" }, r.interpretation), h("div", { className: "charts" },
    [["Elapsed time, seconds", "median_elapsed_s", "s"], ["Throughput, jobs per second", "median_throughput_jobs_per_s", "jobs/s"], ["Mean queue wait, milliseconds", "median_mean_wait_ms", "ms"]].map(([title, key, unit]) =>
      chart(title, (box) => bars(box, { unit, series: [{ name: "median of 3 runs", color: MEASURE }], rows: r.tables.summary.map((row) => ({ label: `${row.workers} worker${row.workers > 1 ? "s" : ""}`, values: [row[key]], tip: ["median of 3 runs"] })) })))), ...numbers(r, ["summary", "raw_runs"])];
  block("T17", "Benchmark", scaling);
  block("T21", "Scaling to eight workers", scaling);
  block("T22", "CPU work and file I/O", (r) => {
    const pick = (load, key) => [1, 4].map((w) => r.tables.summary.find((s) => s.workload === load && s.workers === w)[key]);
    const both = (key) => (box) => bars(box, { unit: "ms", series: [{ name: "1 worker", color: BLUE }, { name: "4 workers", color: ORANGE }], rows: [{ label: "CPU jobs", values: pick("cpu", key) }, { label: "File I/O jobs", values: pick("file_io", key) }] });
    return [h("p", { className: "prose" }, r.interpretation), h("div", { className: "legend" }, h("span", { className: "type-wait" }, "1 worker"), h("span", { className: "type-cpu" }, "4 workers")),
      h("div", { className: "charts" }, chart("Elapsed time, milliseconds", both("median_elapsed_ms")), chart("Process CPU time, milliseconds", both("median_process_cpu_ms"))), ...numbers(r, ["summary", "raw_runs"])];
  });
  block("T25", "Resource monitor", (r) => {
    const s = r.tables.samples, during = s.filter((x) => x.phase === "during"), base = s[0].t_ms, from = during[0].t_ms - base, to = during.at(-1).t_ms - base;
    const series = (key, unit, color) => (box) => line(box, { unit, color, from, to, points: s.map((x) => ({ x: x.t_ms - base, y: x[key], tip: `${x.phase} the workload, ${number((x.t_ms - base) / 1000)} s\n${x.utc}` })) });
    return [h("p", { className: "prose" }, r.interpretation), h("p", { className: "quiet" }, "The shaded band marks the workload."),
      h("div", { className: "charts" }, chart("Process CPU, % of one logical CPU", series("cpu_percent", "%", MEASURE)), chart("Resident memory, MiB", series("rss_mib", "MiB", MEASURE))), ...numbers(r, ["summary", "samples"])];
  });
  $("bench-list").replaceChildren(...blocks);
  for (const render of later) render();
}

// --- compare ----------------------------------------------------------------

let runs = [];
async function loadRuns() {
  runs = await api("/api/runs");
  for (const [id, fallback] of [["run-a", 1], ["run-b", 0]]) {
    const box = $(id), old = box.value;
    box.replaceChildren(...runs.map((r) => h("option", { value: r.run_id }, `${r.run_id} (${r.settings.policy === "priority" ? "priority" : "FCFS"}, ${r.settings.workers}w, ${r.accepted} jobs)`)));
    box.value = runs.some((r) => r.run_id === old) ? old : runs[Math.min(fallback, runs.length - 1)]?.run_id;
  }
  drawComparison();
}
async function drawComparison() {
  const pair = [$("run-a").value, $("run-b").value].map((id) => runs.find((r) => r.run_id === id));
  if (!pair[0] || !pair[1]) { $("comparison").replaceChildren(h("p", { className: "empty" }, "Submit jobs in at least one run first. The sample batch in the Live view is made for this: run it once with FCFS and once with priority scheduling.")); return; }
  const rows = [["Scheduling", (r) => r.settings.policy === "priority" ? "Priority" : "FCFS"], ["Workers", (r) => r.settings.workers], ["Dispatch order (priority)", (r) => r.dispatch_log.slice(0, 40).map((d) => `${d.job} (${d.priority})`).join(", ")],
    ["Peak running", (r) => r.peak_running], ["Mean queue wait", (r) => `${number(r.mean_wait_ms)} ms`], ["Elapsed", (r) => `${number(r.elapsed_s)} s`], ["Throughput", (r) => `${number(r.throughput_jobs_per_s)} jobs/s`],
    ["Completed, failed, rejected", (r) => `${r.completed}, ${r.failed}, ${r.rejected}`]];
  const rebuilt = await Promise.all(pair.map(async (r) => { const x = newRun({ run_id: r.run_id, settings: r.settings }); (await api(`/api/runs/${r.run_id}`)).events.forEach((e) => apply(x, e)); return x; }));
  const span = Math.max(...rebuilt.map((x) => { const j = [...x.jobs.values()].filter((j) => j.finished !== undefined); return j.length ? Math.max(...j.map((k) => k.finished)) - Math.min(...j.map((k) => k.started)) : 1; }));
  const boxes = pair.map(() => h("div"));
  $("comparison").replaceChildren(h("section", { className: "table-box" }, table([{ name: "", get: (r) => r[0] }, ...pair.map((p) => ({ name: p.run_id, get: (r) => r[1](p) }))], rows)),
    h("h3", {}, "Timelines, drawn to the same scale"), h("div", { className: "columns" }, pair.map((p, i) => h("section", { className: "panel" }, h("h2", {}, p.run_id), boxes[i], h("div", { className: "row" }, traceLinks(p.run_id))))));
  boxes.forEach((box, i) => timeline(box, rebuilt[i], 0, span));
}
$("run-a").onchange = $("run-b").onchange = attempt(drawComparison);
$("compare-policies").onclick = attempt(async () => {
  const latest = (id) => runs.find((r) => r.run_id.startsWith(id + "-"))?.run_id;
  if (!latest("T09") || !latest("T10")) throw new Error("Run T09 and T10 in the Test Center first.");
  $("run-a").value = latest("T09"); $("run-b").value = latest("T10");
  await drawComparison();
});

// --- E26 lab ----------------------------------------------------------------

async function loadLab() {
  const options = await api("/api/lab");
  $("lab-form").replaceChildren(h("h2", {}, "Choose your experiment"),
    ...options.map((o, i) => h("label", { className: "option" }, h("input", { type: "radio", name: "test", value: o.test_id, checked: i === 0 }),
      h("span", {}, `${o.test_id}: ${o.question}`, h("small", {}, `${o.factor}: ${o.settings.join(" or ")}. Measures ${o.metric} (${o.unit}).`)))),
    h("label", {}, "Your prediction, with a number and a reason", h("textarea", { name: "prediction", required: true, minLength: 15 })),
    h("button", { className: "primary" }, "Measure"));
}
$("lab-form").onsubmit = attempt(async (e) => {
  const fields = e.target.elements, button = e.target.querySelector("button");
  button.disabled = true; button.textContent = "Measuring…";
  try { drawLab(await api("/api/lab", { test_id: fields.test.value, prediction: fields.prediction.value })); } finally { button.disabled = false; button.textContent = "Measure"; }
});
function drawLab(r) {
  const box = h("div");
  $("lab-result").replaceChildren(h("section", { className: "panel" }, h("h2", {}, `${r.test_id}: ${r.metric}, ${r.unit}`), box,
    h("div", { className: "table-box" }, table([{ name: r.factor, get: (m) => m.setting }, { name: `${r.metric} (${r.unit})`, num: true, get: (m) => number(m.value) }, { name: "Trace", get: (m) => traceLinks(m.trace) }], r.measurements)),
    h("h3", {}, "You predicted"), h("p", { className: "prose" }, r.prediction), h("p", { className: "prose note" }, "The note has your prediction, the conditions, both values and the trace locations. Add your name, interpretation and one limitation yourself. Download the traces as well, because they aren't kept after a restart. Both belong in the private ZIP; don't commit them."),
    h("div", { className: "row" }, h("button", { className: "primary", onclick: () => saveNote(r) }, "Download note"), h("button", { onclick: () => saveTraces(r) }, "Download traces"))));
  bars(box, { unit: r.unit, series: [{ name: r.metric, color: MEASURE }], rows: r.measurements.map((m) => ({ label: m.setting, values: [m.value] })) });
}
function saveNote(r) {
  const [a, b] = r.measurements;
  const text = `# E26 individual experiment: ${r.test_id}\n\n**Name:** (write your name)\n\n**Question:** ${r.question}\n\n**Prediction** (recorded ${r.predicted_utc}, before measuring)\n\n${r.prediction}\n\n` +
    `**Method:** I changed one factor, ${r.factor.toLowerCase()}, and measured the ${r.metric}.\n\n**Controlled conditions:** ${r.conditions}. Same computer, same program version, no other test running.\n\n` +
    `| ${r.factor} | ${r.metric} (${r.unit}) | Trace |\n|---|---|---|\n| ${a.setting} | ${a.value} | ${a.trace} |\n| ${b.setting} | ${b.value} | ${b.trace} |\n\nMeasured ${r.measured_utc}. Trace location: ${traceFile(r)}, one event per line. "#1-24" after a run means its events 1 to 24.\n\n` +
    `**Interpretation:** (your own words: was the prediction right, and why did the value change?)\n\n**One limitation:** (your own words)\n`;
  download(text, `E26-${r.test_id}.md`);
}
const traceFile = (r) => `E26-${r.test_id}-traces.jsonl`;
const saveTraces = (r) => download(Object.values(r.traces).flat().map((e) => JSON.stringify(e) + "\n").join(""), traceFile(r));
function download(text, name) {
  const link = h("a", { href: URL.createObjectURL(new Blob([text], { type: "text/plain" })), download: name });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

// --- connection -------------------------------------------------------------

function connect() {
  const stream = new EventSource("/api/stream");
  stream.onopen = () => { $("offline").hidden = true; };
  stream.onerror = () => { $("offline").hidden = false; };
  stream.addEventListener("run", (m) => { const meta = JSON.parse(m.data); run = newRun(meta); if (meta.label === "LIVE") fillSettings(meta.settings); draw(); });
  stream.addEventListener("trace", (m) => { const events = JSON.parse(m.data); for (const e of events) apply(run, e); clock = performance.now() - events.at(-1).t_ms; draw(); });
  stream.addEventListener("tests", () => loadTests().catch(() => {}));
  stream.addEventListener("process", (m) => { server = JSON.parse(m.data); draw(false); });
}
addEventListener("resize", () => { foldMenu(); if (view === "live") draw(); if (view === "bench") drawBenchmarks(); });
loadLab().catch(() => {});
api("/api/state").then((s) => { if (!settings.workers.value) fillSettings(s.settings); }).catch(() => {});
connect();
show(location.hash.slice(1) || "live");
