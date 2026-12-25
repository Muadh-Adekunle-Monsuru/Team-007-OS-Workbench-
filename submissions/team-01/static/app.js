"use strict";
const $ = id => document.getElementById(id);
let state, catalog, timer;
let selected = 1, view = "jobs", detailVersion = "", responseVersion = 0;
const code = n => "T" + String(n).padStart(2, "0");
const safe = value => String(value ?? "·").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;");
const pretty = value => typeof value === "number" && !Number.isInteger(value) ? value.toFixed(4)
  : typeof value === "object" && value !== null ? JSON.stringify(value) : value;

function notify(message) {
  $("notice").textContent = message;
  $("notice").hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => $("notice").hidden = true, 3700);
}

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw Error(data.error);
  return data;
}

function post(path, body = {}) {
  return request("/" + path, {
    method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify(body)
  });
}

async function send(path, body) {
  try {
    const result = await post(path,body);
    if (result.reason) notify(result.reason);
    if (result.id) notify("Accepted " + result.id);
    await refresh();
    return result;
  } catch (error) { notify(error.message); }
}

function formData(form) {
  const data = {};
  for (const [key, value] of new FormData(form)) {
    const type = form.elements[key].type;
    data[key] = type === "number" ? Number(value) : type === "checkbox" ? true : value;
  }
  return data;
}

function table(rows, columns, labels = columns) {
  const head = labels.map(name => "<th>" + safe(name) + "</th>").join("");
  const body = rows.map(row => "<tr>" + columns.map(name => {
    let cls = "";
    if (name === "state" || name === "event") cls = safe(row[name]);
    if (name === "reason") cls = "Rejected";
    return '<td class="' + cls + '">' + safe(pretty(row[name])) + "</td>";
  }).join("") + "</tr>").join("");
  return "<table><thead><tr>" + head + "</tr></thead><tbody>" + body + "</tbody></table>";
}

function eventTable(events) {
  const records = events.map(({ms,event,id,worker,...info}) => ({ms,event,id,worker,info}));
  return table(records, ["ms","event","id","worker","info"]);
}

function renderRecords(p) {
  let html;
  if (view === "jobs") {
    const columns = ["id","tag","kind","state","priority","worker","result","error","submitted","start","finish","params","units"];
    const hasCounter = p.jobs.some(j => j.shared_at_finish !== undefined);
    if (hasCounter) columns.splice(6, 0, "shared_at_finish");
    const labels = columns.map(key => key === "shared_at_finish" ? "Shared total" : key);
    const note = hasCounter ? "Shared total is the counter at that job's last increment. Result is the job's own contribution. " : "";
    html = p.jobs.length ? "<p>" + note + "All times in milliseconds since the start of this run.</p>" + table(p.jobs.slice().reverse(),columns,labels) : "<p>Submit a job to trace its execution here.</p>";
  } else if (view === "dispatch") {
    const rows = dispatches(p).map((job,index) => ({
      ...job, order:index+1, duration:job.finish === null ? null : job.finish-job.start
    }));
    html = table(rows, ["order","tag","priority","worker","state","start","finish","duration","id"],
      ["Start #","Tag","Priority","Worker","State","Start ms","Finish ms","Duration ms","ID"]);
  } else if (view === "events") {
    html = "<p>Latest 100 events in milliseconds since reset. Export the run for the complete log.</p>" +
      eventTable(p.events.slice().reverse());
  } else {
    html = p.rejections.length ? table(p.rejections.slice().reverse(), ["ms","kind","reason","tag","args","units","priority"]) : "<p>No rejected submissions in this run.</p>";
  }
  if ($("records").innerHTML !== html) $("records").innerHTML = html;
}

const demoPriorities = [3, 1, 2, 1, 4, 2];
const poolFields = ["policy", "workers", "capacity", "budget"];
let displayedRun = null;
let loadingBatch = false;
let cancelling = false;
let stepping = false;
let previousUrl = null;

function poolOptions() {
  const fields = $("reset").elements;
  return {policy: fields.policy.value, workers: fields.workers.valueAsNumber,
    capacity: fields.capacity.valueAsNumber, budget: fields.budget.valueAsNumber};
}

function updateControls() {
  if (!state) return;
  const p = state.pool;
  const active = p.queue.length || Object.keys(p.active).length;
  const busy = Boolean(cancelling || state.resetting || state.current || loadingBatch || stepping);
  const options = poolOptions();
  const changed = poolFields.some(key => options[key] !== state.defaults[key]);
  $("options").disabled = Boolean(busy || active || p.state === "Draining");
  $("configure").textContent = changed ? "Apply & start fresh" : "Start fresh run";
  const rule = p.settings.policy === "FCFS" ? "FCFS takes the earliest arrival. Priority values are ignored."
    : "Lowest number first. Ties follow arrival order. Running jobs finish normally.";
  $("rule").textContent = changed ? "Apply the new settings before submitting. This starts a fresh run." :
    p.state === "Stopped" ? "Pool stopped. Start a fresh run to accept jobs." :
    rule + (active ? " Settings unlock when all jobs finish." : "");
  $("rule").classList.toggle("pending", changed);
  $("manual").hidden = p.manual === undefined || p.manual;
  $("manual").disabled = busy || changed || p.state !== "Open" || Boolean(Object.keys(p.active).length);
  $("pause").hidden = Boolean(p.manual);
  $("steps").hidden = !p.manual;
  if (p.manual) {
    const free = p.settings.workers - Object.keys(p.active).length;
    const blocked = p.queue.length && p.jobs.find(j => j.id === p.queue[0]).units + p.used > p.settings.budget;
    $("next").disabled = $("fill").disabled = Boolean(busy || p.step_slots || !free || !p.queue.length || blocked);
    $("free").disabled = busy;
    $("stepHelp").textContent = blocked ? "The next job needs more budget. Release a held worker." :
      p.held.length ? "Held workers own their jobs. Release a job to execute it. Waiting jobs stay queued." :
      p.queue.length ? "Start one job or fill all available workers. Each job stops at a gate before doing its work." :
      "Queue jobs, then choose how many workers to start. Run freely exits step mode.";
  }
  $("pause").textContent = p.paused ? "Resume dispatch" : "Pause dispatch";
  $("pause").disabled = $("stop").disabled = busy || p.state !== "Open" || changed;
  $("submit").disabled = busy || changed;
  $("demo").disabled = busy || changed || p.state !== "Open" || Boolean(active) || p.settings.capacity < 6;
  $("demo").textContent = p.paused ? "Queue 6 requests" : "Run 6 requests together";
  const settingsPriority = p.settings.policy === "Priority";
  $("demoHint").textContent = p.settings.capacity < 6 ? "Set at least 6 waiting slots to preload the demo." :
    active ? "Finish the current jobs to run the demo." :
    "A to F · " + (p.manual ? "5 ms" : "4 s") + " each · " + p.settings.workers + (p.settings.workers === 1 ? " worker" : " workers") + (settingsPriority ? " · Lowest number first" : " · FCFS ignores priorities");
  const ms = $("duration").valueAsNumber;
  $("durationHint").textContent = Number.isFinite(ms) && ms >= 0 ?
    (ms / 1000) + " seconds per job." + (ms < 160 && !p.manual ? " For live viewing, use 5000 ms or Step mode." : "") :
    "Use 0 to 60,000 ms per job.";
  const count = $("count").valueAsNumber;
  $("priorityLabel").textContent = count > 1 ? "Priority list" : "Priority";
  $("priorityHint").textContent = (count > 1 ? "Edit each job or enter one number for all in Priority list. " : "") +
    (settingsPriority ? "0 goes first. Ties follow arrival order." : "FCFS ignores priorities. Select Priority above to use them.");
  const quantity = count > 1 ? count + " jobs" : "job";
  $("submit").textContent = loadingBatch ? "Loading jobs…" : (p.paused ? "Queue " : "Submit ") + quantity;
}

function renderWorkers(p, jobs) {
  const counts = Array.from({length:p.settings.workers}, () => ({completed:0, failed:0}));
  for (const j of p.jobs) {
    if (j.state === "Completed") counts[j.worker-1].completed++;
    if (j.state === "Failed") counts[j.worker-1].failed++;
  }
  const cards = counts.map(({completed,failed},i) => {
    const j = jobs.get(p.active[i+1]);
    const held = j && p.held?.includes(j.id);
    const release = held && p.manual ? '<button class="release" data-job="' + safe(j.id) + '">Release ' +
      safe(j.tag || "#" + j.seq) + '</button>' : "";
    const label = j ? (held ? "Held · " : "Running · ") + safe(j.tag || "#" + j.seq) + " · P" + j.priority :
      p.state === "Stopped" ? "Stopped" : "Idle";
    return '<div class="worker ' + (j ? "busy" : "") + '"><b>Worker ' + (i+1) +
      '</b><div>' + label + '</div><div class="workerCount">' + completed + " completed" +
      (failed ? " · " + failed + " failed" : "") + "</div>" + release + "</div>";
  }).join("");
  if ($("workers").innerHTML !== cards) $("workers").innerHTML = cards;
}

function dispatches(p) {
  return p.jobs.filter(job => job.start !== null).sort((a,b) => a.start - b.start);
}

function jobChip(j) {
  return '<span class="chip ' + j.state + '">' + safe(j.tag || "#" + j.seq) + " · P" +
    j.priority + (j.worker ? " · W" + j.worker : "") + "</span>";
}

function timeline(ordered) {
  const recent = ordered.slice(-12);
  $("timeline").hidden = !recent.length;
  if (!recent.length) return;
  const origin = recent[0].start;
  const end = Math.max(...recent.map(j => j.finish ?? state.pool.now));
  const span = Math.max(0.001, end - origin);
  const workers = [...new Set(recent.map(j => j.worker))].sort((a,b) => a-b);
  $("window").textContent = "Latest " + recent.length + " starts · " + (span/1000).toFixed(3) + " s";
  $("lanes").innerHTML = workers.map(worker => {
    const bars = recent.filter(j => j.worker === worker).map(j => {
      const offset = 100 * (j.start - origin) / span;
      const duration = (j.finish ?? state.pool.now) - j.start;
      const width = 100 * duration / span;
      const label = safe(j.tag || "#" + j.seq);
      const description = label + " · " + j.state + " · " + duration.toFixed(2) + " ms";
      return '<span class="interval ' + j.state + '" style="left:' + offset + '%;width:' +
        width + '%" title="' + description + '">' + (width > 7 ? label : "") + "</span>";
    }).join("");
    return '<div class="lane"><b>W' + worker + '</b><div>' + bars + '</div></div>';
  }).join("");
  $("scale").innerHTML = [0, 0.25, 0.5, 0.75, 1].map(fraction =>
    "<span>" + (fraction * span / 1000).toFixed(3) + "</span>").join("");
}

function renderLive() {
  const p = state.pool, settings = p.settings;
  if (!state.current && displayedRun !== p.run) {
    displayedRun = p.run;
    for (const key of poolFields) $("reset").elements[key].value = state.defaults[key];
  }
  updateControls();
  const jobs = new Map(p.jobs.map(job => [job.id,job]));
  const running = Object.keys(p.active).length;
  $("settings").textContent = settings.policy + " · Active workers " + running + "/" + settings.workers;
  const metrics = {Waiting:p.queue.length, Running:running, Peak:p.peak,
    Completed:p.jobs.filter(j => j.state === "Completed").length,
    Failed:p.jobs.filter(j => j.state === "Failed").length};
  $("metrics").innerHTML = Object.entries(metrics).map(([label,value]) =>
    '<div class="' + label + '">' + label + "<b>" + value + "</b></div>").join("");
  const cpu = p.jobs.filter(j => j.kind === "cpu");
  $("historyCounter").hidden = !cpu.length;
  $("counterProof").hidden = !cpu.length && $("kind").value !== "cpu";
  $("counterProof").textContent = "Shared counter: 0";
  if (cpu.length) {
    const target = cpu.reduce((sum,j) => sum + j.params.steps, 0);
    const format = n => n.toLocaleString("en-US");
    $("counterProof").textContent = "Shared counter: " + format(p.counter) + " / " + format(target) +
      " increments · " + cpu.length + (cpu.length === 1 ? " CPU job" : " CPU jobs") +
      (cpu.every(j => j.params.steps === cpu[0].params.steps) ? " × " + format(cpu[0].params.steps) : "");
  }
  $("historyCounter").textContent = $("counterProof").textContent;
  $("capacity").textContent = p.queue.length + " / " + settings.capacity + " slots";
  $("budget").textContent = "Budget " + p.used + "/" + settings.budget;
  $("slots").innerHTML = Array.from({length:Math.min(settings.capacity,100)}, (_,i) =>
    i < p.queue.length * Math.min(1,100/settings.capacity) ? '<i class="busy"></i>' : "<i></i>").join("");
  $("queued").innerHTML = p.queue.length ? p.queue.map(id => jobChip(jobs.get(id))).join(" → ") :
    '<span class="meta">Queue empty</span>';
  renderWorkers(p, jobs);
  const ordered = dispatches(p);
  timeline(ordered);
  $("orderInfo").textContent = ordered.length > 12 ? "Latest 12 starts · Full list in Dispatch trace" :
    "P = priority · W = worker";
  $("order").innerHTML = ordered.length ? ordered.slice(-12).map(jobChip).join(" → ") :
    '<span class="meta">Jobs appear here as workers start them.</span>';
  document.querySelector('[data-view="rejections"]').textContent = "Rejections (" + p.rejected + ")";
  $("timing").textContent = p.manual || p.events.some(e => e.event === "Step mode enabled") ?
    "Times include manual holds. Use automatic mode for benchmarks." : p.budget_wait ? "Waiting for budget · " + p.budget_wait :
    p.metrics.elapsed_s ? "Finished jobs · " + p.metrics.jobs_s.toFixed(2) +
    " jobs/s · Mean queue wait " + p.metrics.mean_wait_ms.toFixed(2) + " ms" : "";
  renderRecords(p);
}

async function submitGroup(jobs) {
  if (loadingBatch || cancelling) return;
  const run = displayedRun;
  const guard = state.session ? {run} : {};
  if (jobs.length === 1) return send("submit", {...jobs[0], ...guard});
  loadingBatch = true;
  updateControls();
  let accepted = 0, rejected = 0, reason;
  try {
    const snapshot = await request("/state");
    if (snapshot.current || snapshot.pool.run !== run) throw Error("Run changed. Check pool settings.");
    // Assemble all contenders before allowing the scheduler to choose a job.
    const resume = !snapshot.pool.paused && snapshot.pool.state === "Open";
    if (resume) await post("dispatch",guard);
    try {
      for (const job of jobs) {
        if (cancelling || run !== displayedRun) return;
        const reply = await post("submit", {...job, ...guard});
        if (reply.id) accepted++;
        else {
          rejected++;
          reason = reply.reason;
        }
      }
    } finally {
      if (resume && !cancelling) {
        const latest = await request("/state");
        if (latest.pool.run === snapshot.pool.run && latest.pool.paused) await post("dispatch",guard);
      }
    }
    notify(accepted + " accepted" + (rejected ? " · " + rejected + " rejected · " + reason : ""));
  } catch (error) {
    if (!cancelling && run === displayedRun) notify(error.message + " · Check the queue and resume if paused.");
  } finally {
    loadingBatch = false;
    await refresh();
    updateControls();
  }
}

// Keep individual fields and the compact, pasteable priority list in sync.
function priorityInput(label, value) {
  const field = document.createElement("label");
  field.textContent = label;
  const input = document.createElement("input");
  input.type = "number";
  input.min = 0;
  input.max = 9999;
  input.required = true;
  input.defaultValue = value;
  input.setAttribute("aria-label", label + " priority");
  field.append(input);
  return field;
}

const demoLabels = ["A", "B", "C", "D", "E", "F"];
$("demoGrid").replaceChildren(...demoLabels.map((label,i) => priorityInput(label, demoPriorities[i])));

function readGrid(grid) {
  return Array.from(grid.querySelectorAll("input"), input => input.value);
}

function syncList() {
  const values = readGrid($("priorityGrid"));
  $("priority").value = values.every(v => v === values[0]) ? values[0] : values.join(",");
}

function syncGrid(resize = false) {
  const count = $("count").valueAsNumber;
  if (!$("count").validity.valid) return;
  const grid = $("priorityGrid");
  const parts = $("priority").value.split(",").map(s => s.trim());
  if (resize && parts.length > 1) {
    while (parts.length < count) parts.push("1");
    parts.length = count;
    $("priority").value = parts.join(",");
  }
  grid.hidden = count === 1;
  if (grid.hidden) {
    grid.replaceChildren();
    return;
  }
  const values = Array.from({length:count}, (_,i) => parts.length === 1 ? parts[0] : parts[i] ?? "");
  if (grid.children.length !== count) {
    grid.replaceChildren(...values.map((v,i) => priorityInput("Job " + (i+1), v)));
  } else {
    values.forEach((v,i) => grid.children[i].firstElementChild.value = v);
  }
}

function customJobs(form) {
  const {count, priority, tag, ...params} = formData(form);
  const values = priority.split(",").map(s => s.trim());
  if ((values.length !== 1 && values.length !== count) ||
      values.some(value => !/^\d+$/.test(value) || Number(value) > 9999)) {
    notify("Enter one priority or one per job, each from 0 to 9999.");
    return;
  }
  const jobs = Array.from({length:count}, (_,i) => ({
    ...params, priority:Number(values[values.length === 1 ? 0 : i]),
    tag: count === 1 ? tag : (tag || "Job") + "-" + (i+1)
  }));
  return submitGroup(jobs);
}

function savePrevious(trace) {
  if (trace.jobs.length || trace.rejections.length) {
    if (previousUrl) URL.revokeObjectURL(previousUrl);
    previousUrl = URL.createObjectURL(new Blob([JSON.stringify(trace)],{type:"application/json"}));
    $("previous").href = previousUrl;
    $("previous").hidden = false;
  }
}

async function stopAndReset() {
  if (cancelling) return;
  cancelling = true;
  $("cancelRun").disabled = true;
  $("cancelRun").textContent = "Stopping…";
  try {
    const {trace} = await post("cancel", {session:state.session});
    savePrevious(trace);
    const count = trace.jobs.filter(j => j.state === "Cancelled").length;
    notify("Pool reset · " + count + " cancelled jobs · Counter reset to zero");
  } catch (error) {
    notify(error.message);
  } finally {
    cancelling = false;
    await refresh();
  }
}

async function resetPool() {
  try {
    const trace = await request("/trace");
    if (trace.run !== displayedRun) throw Error("Run changed. Check settings and retry.");
    await post("reset",state.session ? {...poolOptions(), run:displayedRun} : poolOptions());
    savePrevious(trace);
    await refresh();
  } catch (error) { notify(error.message); }
}

const demoHelp = {
  6: "Hold the worker and inspect the two waiting jobs and the full-queue rejection.",
  9: "Prepare demo queues A, B and C on one worker. Click Release dispatch, then compare the arrival and start columns. Run T09 releases automatically.",
  10: "Prepare demo holds A and queues the other three jobs. Click Release A, then check that A finishes before C starts.",
  11: "Compare all three counters. Select a trial to see each job's measured increments and the worker that performed them.",
  12: "Compare the parsed file records with the job IDs. Each ID must appear once with the text OK.",
  13: "Select any of the ten rounds. Both jobs must acquire A then B and release B then A.",
  14: "Compare the two process IDs, the response from the pipe and the child exit code.",
  15: "Check the first exit code and the next reply. Both jobs use the same parent process.",
  16: "Prepare demo to inspect reserved units, the waiting request and the rejected request before release.",
  17: "Compare the three medians, then inspect the nine raw runs. Timing starts at dispatch release.",
  18: "Prepare demo to see closed admissions and two queued jobs. Release the worker to finish shutdown. Present this case last.",
  19: "Compare the two counter values. The trace shows how both threads can overwrite the same increment.",
  20: "Find the timeout after the threads take opposite locks. Then inspect the two jobs using the same lock order.",
  21: "Compare the four median rows. Eight workers still need two waves to complete twelve waits.",
  22: "Compare elapsed seconds with process CPU seconds for both workloads at one and four workers.",
  23: "Prepare demo to inspect the simulated memory budget. Compare the waiting request with the impossible request.",
  24: "Check all six child replies in order. Each failed helper must release its resources before the next request.",
  25: "Compare timestamped process CPU and resident memory samples before, during and after the 90 jobs."
};

function renderCheckpoint() {
  $("checkpoint").hidden = !state.ready;
  if (!state.ready) return;
  const p = state.pool;
  const name = j => safe(j.tag || "Job " + j.seq) + " · P" + j.priority +
    (j.units ? " · " + j.units + (state.current === 23 ? " MiB" : " units") : "");
  const jobs = new Map(p.jobs.map(j => [j.id,j]));
  const queue = p.queue.map(id => '<span class="chip Waiting">' + name(jobs.get(id)) + '</span>');
  const held = p.held.map(id => '<span class="chip Running">' + name(jobs.get(id)) + '</span>');
  const rejected = p.rejections.map(r => '<span class="chip Rejected">' +
    (r.units ? r.units + (state.current === 23 ? " MiB · " : " units · ") : "") + safe(r.reason) + '</span>');
  $("pauseTitle").textContent = code(state.current) + " · " + catalog[state.current-1][0] +
    " · " + p.settings.workers + (p.settings.workers === 1 ? " worker" : " workers") +
    (p.used ? " · Budget " + p.used + "/" + p.settings.budget : "");
  $("continue").textContent = state.current === 9 ? "Release dispatch" :
    state.current === 10 ? "Release A" : "Release worker";
  $("holdInfo").innerHTML = (held.length ? "Held " + held.join(" ") : "Dispatch paused") +
    ' &nbsp; Waiting ' + queue.join(" → ") + (rejected.length ? ' &nbsp; Rejected ' + rejected.join(" ") : "");
}

function renderTests() {
  const history = state.history;
  const passed = Object.values(state.results).filter(r => r.status === "PASS").length;
  const failures = history.filter(row => row[1] === "FAIL").length;
  $("summary").textContent = passed + " / 25 passing · " + failures + " failed attempts";
  $("running").textContent = state.current ? "Running " + code(state.current) + " · " + catalog[state.current-1][0] : "Ready";
  const active = state.pool.queue.length || Object.keys(state.pool.active).length || state.pool.state === "Draining";
  const busy = Boolean(cancelling || state.resetting || state.current || loadingBatch || active);
  $("groups").hidden = !state.guided_cases;
  $("prepare").hidden = !state.guided_cases?.includes(selected);
  $("testHint").textContent = state.current ? (state.ready ? "Waiting for your release above." : "Running " + code(state.current)) :
    active ? "Finish manual jobs or use Stop & reset before testing." : "Tests use fresh pools. Export manual work first.";
  for (const button of document.querySelectorAll("#single, #all, #prepare, #groups button")) button.disabled = busy;
  if (state.ready) $("running").textContent = code(state.current) + " · Waiting for release";
  const list = catalog.map(([name],i) => {
    const id = code(i+1);
    const status = state.current === i+1 ? "RUN" : state.results[id]?.status || "";
    return '<button class="case ' + (selected === i+1 ? "selected" : "") + '" data-n="' + (i+1) +
      '"><small>' + id + "</small>" + safe(name) + '<span class="' + status + '">' + status + "</span></button>";
  }).join("");
  if ($("cases").innerHTML !== list) {
    const changed = $("cases").querySelector(".selected")?.dataset.n !== String(selected);
    $("cases").innerHTML = list;
    if (changed) {
      const current = $("cases").querySelector(".selected");
      $("cases").scrollTop += current.getBoundingClientRect().top - $("cases").getBoundingClientRect().top - 80;
    }
  }
  const version = selected + "/" + (state.results[code(selected)]?.index ?? "none") + "/" + (selected === state.current);
  if (detailVersion === version) return;
  detailVersion = version;
  const [title, input, expected] = catalog[selected-1];
  $("title").textContent = code(selected) + " · " + title;
  $("input").textContent = input;
  $("expected").textContent = expected;
  $("single").textContent = "Run " + code(selected);
  $("caseHelp").hidden = !demoHelp[selected];
  $("caseHelp").textContent = demoHelp[selected] || "";
  if (selected === state.current) {
    responseVersion++;
    $("attempt").hidden = true;
    $("observed").textContent = "This run is in progress. Results will appear here when it finishes.";
    return;
  }
  const attempts = history.map(([id,status],i) => id === code(selected)
    ? new Option("Run " + (i+1) + " · " + status, i) : null).filter(Boolean).reverse();
  $("attempt").replaceChildren(...attempts);
  $("attempt").hidden = !attempts.length;
  loadResult();
}

function evidenceTable(title, rows, keys, labels) {
  return "<h4>" + safe(title) + '</h4><div class="scroll">' + table(rows,keys,labels) + "</div>";
}

function schedulingEvidence(trace) {
  const jobs = new Map(trace.jobs.map(j => [j.id,j]));
  const starts = trace.events.filter(e => e.event === "Running").map((e,i) =>
    ({...jobs.get(e.id), order:i+1, start:e.ms}));
  const chips = rows => rows.map(jobChip).join(" → ");
  return '<div class="scheduleProof"><h4>Arrival order</h4>' + chips(trace.jobs) +
    '<h4>Actual dispatch order</h4>' + chips(starts) + '</div>' +
    evidenceTable("Dispatch log",starts,["order","tag","priority","seq","worker","start","finish"],
      ["Start #","Job","Priority","Arrival #","Worker","Start ms","Finish ms"]);
}

function trialEvidence(id, trace) {
  const jobs = trace.jobs;
  if (id === "T11") {
    return evidenceTable("Shared counter by job",jobs,["seq","worker","increments","shared_at_finish"],
      ["Job","Worker","Increments","Counter at last increment"]);
  }
  if (id === "T12") {
    const records = trace.events.find(e => e.event === "Parsed file")?.records || [];
    const accepted = new Set(jobs.map(j => j.id));
    return evidenceTable("Parsed file", records.map(r => ({...r,accepted:accepted.has(r.id)})),
      ["id","text","accepted"],["Record ID","Text","ID accepted"]);
  }
  if (id === "T13" || id === "T20") {
    const locks = trace.events.filter(e => ["First lock","Timeout","Acquired","Unlock"].includes(e.event));
    return evidenceTable("Lock events",locks.map(e => {
      const job = jobs.find(j => j.id === e.id);
      return {...e,order:e.order || job?.params.order,worker:job?.worker,resource:e.resource || e.held};
    }),["ms","order","worker","event","resource"],["ms","Requested","Worker","Action","Lock"]);
  }
  if (["T16","T18","T23"].includes(id)) {
    const events = trace.events.filter(e => ["Reserved","Released","Budget wait","Rejected","Admissions closed","Stopped"].includes(e.event));
    return evidenceTable("Resource and admission events",events,["ms","event","used","requested","reason","joined"]);
  }
  return "";
}

async function loadResult() {
  const version = ++responseVersion;
  $("observed").textContent = "Run this case to inspect its measurements and trace.";
  if ($("attempt").hidden) return;
  try {
    const result = await request("/result/" + $("attempt").value);
    if (responseVersion !== version) return;
    const obs = result.observed;
    let content = '<p class="verdict ' + safe(result.status) + '">' + safe(result.status) + " · " +
      safe(result.test) + (result.error ? " · " + safe(result.error) : "") + "</p>";
    if (["T09","T10"].includes(result.test) && result.traces.length) {
      content += schedulingEvidence(result.traces[0]);
    }
    if (obs.interpretation) content += "<p>" + safe(obs.interpretation) + "</p>";
    for (const [key,rows] of Object.entries(obs)) {
      if (key === "dispatch" || key === "interpretation") continue;
      if (Array.isArray(rows) && rows.length && typeof rows[0] === "object") {
        const keys = Object.keys(rows[0]);
        if (keys.includes("run")) keys.push(...keys.splice(keys.indexOf("run"),1));
        content += evidenceTable(key,rows,keys,keys.map(k => k.replaceAll("_"," ")));
      } else if (key === "final" || key === "job") {
        content += evidenceTable(key,[rows],Object.keys(rows));
      } else {
        const value = Array.isArray(rows) ? rows.join(" → ") : pretty(rows);
        content += "<p><b>" + safe(key.replaceAll("_"," ")) + "</b> " + safe(value) + "</p>";
      }
    }
    $("observed").innerHTML = content + '<h4>Trace by run</h4><select aria-label="Trace" id="traceSelect"></select><div id="traceInfo"></div><div id="trialEvidence"></div><h4>Complete event log</h4><div id="log" class="scroll"></div><details><summary>Complete result</summary><pre></pre></details>';
    $("observed").querySelector("pre").textContent = JSON.stringify(result,null,2);
    const download = document.createElement("a");
    download.href = "/result/" + $("attempt").value;
    download.download = result.test + "-attempt-" + (Number($("attempt").value)+1) + ".json";
    download.textContent = "Export " + result.test + " JSON ↓";
    $("observed").prepend(download);
    const select = $("traceSelect");
    result.traces.forEach((t,i) => select.add(new Option((i+1) + " · " + t.run, i)));
    select.onchange = () => {
      const t = result.traces[select.value];
      if (!t) return;
      $("traceInfo").textContent = t.settings.policy + " · " + t.settings.workers +
        (t.settings.workers === 1 ? " worker" : " workers") + " · " + t.settings.capacity + " slots · Peak " + t.peak;
      $("trialEvidence").innerHTML = trialEvidence(result.test,t);
      $("log").innerHTML = eventTable(t.events);
    };
    select.onchange();
  } catch (error) { notify(error.message); }
}

let serial = 0;
async function refresh() {
  const stamp = ++serial;
  try {
    if (!catalog) catalog = await request("/catalog");
    const snapshot = await request("/state");
    if (stamp !== serial) return;
    state = snapshot;
    renderCheckpoint();
    $("legacy").hidden = Boolean(state.guided_cases);
    if (!state.guided_cases) $("legacy").textContent = "Older server · Restart for guided demos";
    $("cancelRun").hidden = !state.session;
    $("cancelRun").disabled = cancelling || state.resetting;
    $("cancelRun").textContent = cancelling || state.resetting ? "Stopping…" : "Stop & reset";
    $("status").textContent = "● " + (state.current ? code(state.current) + " · " : "") +
      (state.pool.manual ? "Step mode" : state.pool.paused ? "Paused" : state.pool.state);
    if ($("tests").hidden) renderLive();
    else renderTests();
  } catch (error) { $("status").textContent = "Offline · " + error.message; }
}

function tab(test) {
  $("live").hidden = test;
  $("tests").hidden = !test;
  $("testsTab").classList.toggle("selected", test);
  $("liveTab").classList.toggle("selected", !test);
  refresh();
}

$("testsTab").onclick = () => tab(true);
$("liveTab").onclick = $("watch").onclick = () => tab(false);
$("kind").onchange = () => {
  if (state) renderLive();
  for (const id of ["wait","child","cpu"]) {
    $(id).hidden = id !== $("kind").value;
    $(id).querySelectorAll("input").forEach(input => input.disabled = $(id).hidden);
  }
};
$("kind").onchange();
$("submitJob").onsubmit = e => { e.preventDefault(); customJobs(e.target); };
$("demoForm").onsubmit = e => {
  e.preventDefault();
  submitGroup(readGrid($("demoGrid")).map((priority,i) =>
    ({kind:"wait",ms:state.pool.manual ? 5 : 4000,priority:Number(priority),tag:demoLabels[i]})));
};
async function control(action, data = {}) {
  if (stepping || loadingBatch) return;
  stepping = true;
  updateControls();
  try {
    await send(action, {run: displayedRun, ...data});
  } finally {
    stepping = false;
    updateControls();
  }
}

$("manual").onclick = () => control("manual");
$("next").onclick = () => control("step", {count: 1});
$("fill").onclick = () => control("step", {count: state.pool.settings.workers});
$("free").onclick = () => control("automatic");
$("workers").onclick = event => {
  const button = event.target.closest("[data-job]");
  if (button) control("release-job", {id:button.dataset.job});
};
$("cancelRun").onclick = stopAndReset;
$("pause").onclick = () => send("dispatch",{run:displayedRun});
$("stop").onclick = () => send("stop",{run:displayedRun});
$("reset").oninput = $("duration").oninput = updateControls;
$("count").oninput = () => { syncGrid(true); updateControls(); };
$("priority").oninput = () => syncGrid();
$("priorityGrid").oninput = syncList;
syncGrid();
$("reset").onsubmit = e => { e.preventDefault(); resetPool(); };
$("cases").onclick = e => {
  const button = e.target.closest("button");
  if (button) { selected = Number(button.dataset.n); renderTests(); }
};
$("attempt").onchange = loadResult;
function openCase(number) {
  selected = number;
  tab(true);
  if (state && catalog) {
    renderTests();
    $("cases").querySelector(".selected")?.scrollIntoView({block:"nearest"});
    window.scrollTo(0,0);
  }
}
for (const button of document.querySelectorAll("[data-open]")) {
  button.onclick = () => openCase(Number(button.dataset.open));
}
$("continue").onclick = async () => {
  selected = state.current;
  const run = state.pool.run;
  tab(true);
  await send("continue", {run});
  window.scrollTo(0,0);
};
function runTests(number, options = {}) {
  return send("test",{number,run:state.pool.run,...options});
}
$("single").onclick = () => runTests(selected);
$("prepare").onclick = async () => {
  if (await runTests(selected, {guided:true})) window.scrollTo(0,0);
};
$("all").onclick = () => runTests(0);
for (const button of document.querySelectorAll("#groups button")) {
  button.onclick = () => {
    openCase(Number(button.dataset.first));
    runTests(selected, {last:Number(button.dataset.last)});
  };
}
document.querySelectorAll("[data-view]").forEach(button => button.onclick = () => {
  view = button.dataset.view;
  document.querySelectorAll("[data-view]").forEach(b => b.classList.toggle("selected", b === button));
  renderRecords(state.pool);
});
async function poll() {
  await refresh();
  setTimeout(poll, state?.current || state?.pool.jobs.some(j => !j.finish) ? 160 : 750);
}
function caseFromLink() {
  const match = /^#T(0[1-9]|1[0-9]|2[0-5])$/i.exec(location.hash);
  if (match) openCase(Number(match[1]));
}
window.addEventListener("hashchange", caseFromLink);
caseFromLink();
poll();
