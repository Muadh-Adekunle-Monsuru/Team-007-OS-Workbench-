(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;");

  let liveEvents = [];
  let stateTimer = null;
  let testTimer = null;
  let configSynced = false;

  const E26_FACTORS = {
    T19: [{ id: "iterations", label: "iterations per thread", a: 100, b: 400 }],
    T20: [{ id: "timeout_ms", label: "lock timeout (ms)", a: 100, b: 300 }],
    T21: [{ id: "wait_ms", label: "W(n) duration (ms)", a: 100, b: 250 }],
    T22: [
      { id: "io_cycles", label: "fsync I/O cycles", a: 6, b: 18 },
      { id: "io_bytes", label: "bytes per fsync cycle", a: 2048, b: 16384 },
    ],
    T23: [{ id: "budget_mib", label: "simulated budget (MiB)", a: 8, b: 16 }],
    T24: [{ id: "cycles", label: "fault sequence repeats", a: 2, b: 4 }],
    T25: [
      { id: "job_count", label: "CPU job count", a: 45, b: 90 },
      { id: "workers", label: "worker threads", a: 1, b: 4 },
    ],
  };

  function showBanner(msg, ok = true) {
    const el = $("banner");
    el.textContent = msg;
    el.className = `banner ${ok ? "ok" : "err"}`;
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.add("hidden"), 4500);
  }

  async function api(url, opts = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...opts,
    });
    const data = await resp.json().catch(() => ({}));
    return { ok: resp.ok, status: resp.status, data };
  }

  // ---------------- Tabs ----------------
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $("tab-" + btn.dataset.tab).classList.add("active");
      if (btn.dataset.tab === "tests" || btn.dataset.tab === "e26") {
        refreshTests();
      }
    });
  });

  // ---------------- Dynamic Job Params ----------------
  function syncJobParamInputs() {
    const t = $("job-type").value;
    document.querySelectorAll(".param-group").forEach((g) => g.classList.add("hidden"));
    const grp = $("params-" + t);
    if (grp) grp.classList.remove("hidden");
  }
  $("job-type").addEventListener("change", syncJobParamInputs);
  syncJobParamInputs();

  async function loadPresets() {
    const { ok, data } = await api("/api/presets");
    if (!ok || !data.presets) return;
    const bar = $("preset-bar");
    bar.innerHTML = "";
    data.presets.forEach((p) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "preset-btn";
      b.textContent = p.label;
      b.addEventListener("click", () => {
        $("job-type").value = p.type;
        $("job-priority").value = p.priority ?? 5;
        syncJobParamInputs();
        const pm = p.params || {};
        if (p.type === "wait") $("p-duration").value = pm.duration_ms ?? 250;
        if (p.type === "cpu") $("p-increments").value = pm.increments ?? 10000;
        if (p.type === "file_append") {
          $("p-text").value = pm.text ?? "OK";
          $("p-filename").value = pm.filename ?? "records.jsonl";
        }
        if (p.type === "file_io") {
          $("p-cycles").value = pm.cycles ?? 12;
          $("p-bytes").value = pm.bytes ?? 4096;
        }
        if (p.type === "lock_pair") {
          $("p-lock-order").value = (pm.order || ["A", "B"]).join(",");
          $("p-hold-ms").value = pm.hold_ms ?? 50;
        }
        if (p.type === "ipc_sum") {
          $("p-ipc-a").value = pm.a ?? 7;
          $("p-ipc-b").value = pm.b ?? 5;
          $("p-ipc-fail").value = pm.fail_exit_code ?? 0;
        }
      });
      bar.appendChild(b);
    });
  }

  // ---------------- Submit Job ----------------
  $("job-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const type = $("job-type").value;
    const priority = parseInt($("job-priority").value, 10);
    const baseTag = $("job-tag").value.trim() || null;
    const units = parseInt($("job-units").value, 10) || 0;
    const batch = Math.max(1, Math.min(50, parseInt($("job-batch").value, 10) || 1));

    let params = {};
    if (type === "wait") params = { duration_ms: Number($("p-duration").value) };
    if (type === "cpu") params = { increments: parseInt($("p-increments").value, 10) };
    if (type === "file_append") params = { text: $("p-text").value, filename: $("p-filename").value };
    if (type === "file_io") params = { cycles: parseInt($("p-cycles").value, 10), bytes: parseInt($("p-bytes").value, 10) };
    if (type === "lock_pair") params = { order: $("p-lock-order").value.split(","), hold_ms: Number($("p-hold-ms").value) };
    if (type === "ipc_sum") {
      params = {
        a: parseInt($("p-ipc-a").value, 10),
        b: parseInt($("p-ipc-b").value, 10),
        fail_exit_code: parseInt($("p-ipc-fail").value, 10),
      };
    }

    let accepted = 0;
    let rejected = 0;
    let lastReason = "";
    for (let i = 0; i < batch; i++) {
      const tag = baseTag ? (batch > 1 ? `${baseTag}-${i + 1}` : baseTag) : null;
      const res = await api("/api/jobs", {
        method: "POST",
        body: JSON.stringify({ type, params, priority, client_tag: tag, resource_units: units }),
      });
      if (res.data.accepted) {
        accepted++;
      } else {
        rejected++;
        lastReason = res.data.record?.reason || res.data.error || "Rejected";
      }
    }
    if (rejected > 0) {
      showBanner(`Submitted ${accepted}, rejected ${rejected}: ${lastReason}`, false);
    } else {
      showBanner(`Accepted ${accepted} ${type} job(s).`, true);
    }
    refreshState();
  });

  // ---------------- Config & Pool Controls ----------------
  $("config-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const res = await api("/api/config", {
      method: "POST",
      body: JSON.stringify({
        worker_count: parseInt($("cfg-workers").value, 10),
        queue_capacity: parseInt($("cfg-capacity").value, 10),
        policy: $("cfg-policy").value,
        resource_budget: parseInt($("cfg-budget").value, 10),
        budget_unit: $("cfg-unit").value.trim() || "units",
      }),
    });
    if (res.ok) {
      showBanner("Pool settings updated.", true);
      refreshState();
    } else {
      showBanner(res.data.error || "Failed to update settings", false);
    }
  });

  $("btn-pause").addEventListener("click", async () => {
    await api("/api/dispatch/pause", { method: "POST" });
    showBanner("Dispatch paused. New jobs will stay in the waiting queue until released.", true);
    refreshState();
  });
  $("btn-release").addEventListener("click", async () => {
    await api("/api/dispatch/release", { method: "POST" });
    showBanner("Dispatch released.", true);
    refreshState();
  });
  $("btn-reset").addEventListener("click", async () => {
    await api("/api/reset", { method: "POST", body: JSON.stringify({}) });
    liveEvents = [];
    configSynced = false;
    showBanner("Workbench state, shared counter, and temp files reset.", true);
    refreshState();
  });
  $("btn-stop").addEventListener("click", async () => {
    const res = await api("/api/stop", { method: "POST" });
    if (res.ok) {
      const s = res.data.summary;
      showBanner(`Graceful stop finished: joined ${s.joined_workers} workers, closed ${s.closed_files} files.`, true);
      refreshState();
    }
  });
  $("btn-start").addEventListener("click", async () => {
    await api("/api/start", { method: "POST" });
    showBanner("Worker pool restarted.", true);
    refreshState();
  });

  // ---------------- Live State Rendering ----------------
  function renderState(st) {
    const cfg = st.config;
    const stats = st.stats;
    const proc = st.process || {};

    if (!configSynced) {
      $("cfg-workers").value = cfg.worker_count;
      $("cfg-capacity").value = cfg.queue_capacity;
      $("cfg-policy").value = cfg.policy;
      $("cfg-budget").value = cfg.resource_budget;
      $("cfg-unit").value = cfg.budget_unit;
      configSynced = true;
    }

    $("proc-pid").textContent = proc.pid ?? "-";
    $("proc-cpu").textContent = `${proc.cpu_percent ?? 0}%`;
    $("proc-rss").textContent = `${proc.rss_mib ?? 0} MiB`;

    let poolLabel = "Running";
    if (stats.stopped) poolLabel = "Stopped";
    else if (stats.stopping) poolLabel = "Draining";
    else if (stats.dispatch_paused) poolLabel = "Dispatch Paused";
    $("pool-state").textContent = poolLabel;
    $("btn-start").classList.toggle("hidden", !stats.stopped);
    $("btn-stop").classList.toggle("hidden", stats.stopped);

    $("kpi-waiting").textContent = `${stats.waiting} / ${cfg.queue_capacity}`;
    $("kpi-running").textContent = `${stats.running} / ${stats.peak_running}`;
    $("kpi-done").textContent = `${stats.completed} / ${stats.failed}`;
    $("kpi-rejected").textContent = `${stats.rejected}`;
    $("kpi-counter").textContent = stats.shared_counter.toLocaleString();
    $("kpi-budget").textContent =
      stats.budget_limit > 0
        ? `${stats.budget_used} / ${stats.budget_limit} ${stats.budget_unit}`
        : "Off";
    $("kpi-sys").textContent = `${stats.open_files} / ${stats.active_children}`;

    // Waiting queue chips
    $("waiting-badge").textContent = st.waiting_queue.length;
    const wList = $("waiting-list");
    if (st.waiting_queue.length === 0) {
      wList.className = "chip-list empty-hint";
      wList.textContent = "No jobs waiting";
    } else {
      wList.className = "chip-list";
      wList.innerHTML = st.waiting_queue
        .map((j) => {
          const tag = j.client_tag ? ` (${esc(j.client_tag)})` : "";
          const u = j.resource_units ? ` · ${j.resource_units}${esc(cfg.budget_unit)}` : "";
          return `<div class="job-chip">${esc(j.id)}${tag} · ${esc(j.type)} · p=${j.priority}${u}</div>`;
        })
        .join("");
    }

    // Workers grid
    $("workers-badge").textContent = st.workers.length;
    $("workers-list").innerHTML = st.workers
      .map((w) => {
        const cur = w.current_job_id ? `Running ${esc(w.current_job_id)}` : w.state === "idle_blocked" ? "Blocked on Condition.wait()" : esc(w.state);
        return `
          <div class="worker-card ${esc(w.state)}">
            <div class="worker-head">
              <span>${esc(w.worker_id)}</span>
              <span class="state-pill state-${w.state === "running" ? "Running" : "Queued"}">${esc(w.state)}</span>
            </div>
            <div>${cur}</div>
            <div class="worker-meta">TID=${esc(w.tid ?? "-")} · ok=${w.completed} · fail=${w.failed} · waits=${w.wait_count}</div>
          </div>`;
      })
      .join("");

    // Job History (newest first)
    const jobsBody = $("jobs-tbody");
    const jobsRev = [...st.jobs].reverse().slice(0, 80);
    jobsBody.innerHTML = jobsRev.length
      ? jobsRev
          .map((j) => {
            const out = j.error ? `ERR: ${j.error}` : j.result ? JSON.stringify(j.result) : "";
            return `
              <tr>
                <td class="mono">${esc(j.id)}</td>
                <td class="mono">${esc(j.type)}</td>
                <td class="mono">${esc(j.client_tag ?? "-")}</td>
                <td>${j.priority}</td>
                <td>${j.resource_units || "-"}</td>
                <td><span class="state-pill state-${esc(j.state)}">${esc(j.state)}</span></td>
                <td class="mono">${esc(j.worker_id ?? "-")}</td>
                <td class="mono">${j.queue_wait_ms ?? "-"}</td>
                <td class="mono">${j.exec_ms ?? "-"}</td>
                <td class="mono">${esc(out.slice(0, 140))}</td>
              </tr>`;
          })
          .join("")
      : `<tr><td colspan="10" class="muted">No accepted jobs yet.</td></tr>`;

    // Rejections
    const rejBody = $("rejections-tbody");
    const rejRev = [...st.rejections].reverse().slice(0, 50);
    rejBody.innerHTML = rejRev.length
      ? rejRev
          .map(
            (r) => `
              <tr>
                <td class="mono">${esc(r.id)}</td>
                <td class="mono">${r.monotonic_ms}</td>
                <td class="mono">${esc(r.type)}</td>
                <td class="mono">${esc(r.code)}</td>
                <td>${esc(r.reason)}</td>
                <td class="mono">${esc(JSON.stringify(r.params))}</td>
              </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="muted">No rejected requests.</td></tr>`;

    if (liveEvents.length === 0 && Array.isArray(st.events)) {
      liveEvents = st.events;
      renderEvents();
    }
  }

  function renderEvents() {
    const filter = $("event-filter").value.trim().toLowerCase();
    const box = $("event-log");
    const list = liveEvents
      .filter((e) => !filter || JSON.stringify(e).toLowerCase().includes(filter))
      .slice(-120)
      .reverse();
    box.innerHTML = list
      .map((e) => {
        const isErr = e.event.includes("fail") || e.event.includes("reject");
        const j = e.job_id ? ` [${esc(e.job_id)}]` : "";
        const w = e.worker_id ? ` (${esc(e.worker_id)})` : "";
        const d = e.details && Object.keys(e.details).length ? " " + esc(JSON.stringify(e.details)) : "";
        return `<div class="trace-line"><span class="trace-time">${e.monotonic_ms}ms</span><span class="${isErr ? "trace-err" : "trace-ev"}">${esc(e.event)}</span>${j}${w}${d}</div>`;
      })
      .join("");
  }
  $("event-filter").addEventListener("input", renderEvents);

  async function refreshState() {
    const { ok, data } = await api("/api/state?events=120");
    if (ok) renderState(data);
  }

  function connectSSE() {
    const dot = $("sse-pill").querySelector(".dot");
    const txt = $("sse-text");
    const es = new EventSource("/api/events");
    es.addEventListener("ready", () => {
      dot.className = "dot live";
      txt.textContent = "Live SSE";
    });
    es.addEventListener("trace", (ev) => {
      try {
        const parsed = JSON.parse(ev.data);
        liveEvents.push(parsed);
        if (liveEvents.length > 300) liveEvents = liveEvents.slice(-300);
        renderEvents();
      } catch {}
    });
    es.onerror = () => {
      dot.className = "dot err";
      txt.textContent = "Reconnecting";
    };
  }

  // ---------------- Test Center ----------------
  async function runTests(payload) {
    const res = await api("/api/tests/run", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      showBanner(res.data.error || "Could not start test", false);
      return;
    }
    showBanner(`Started test execution: ${res.data.target}`, true);
    refreshTests();
  }

  $("btn-run-all").addEventListener("click", () => runTests({}));
  $("btn-run-core").addEventListener("click", () =>
    runTests({ test_ids: Array.from({ length: 18 }, (_, i) => `T${String(i + 1).padStart(2, "0")}`) })
  );
  $("btn-run-exp").addEventListener("click", () =>
    runTests({ test_ids: ["T19", "T20", "T21", "T22", "T23", "T24", "T25"] })
  );
  $("btn-close-trace").addEventListener("click", () => $("trace-panel").classList.add("hidden"));

  async function inspectTest(testItem) {
    const r = testItem.result;
    if (!r) return;
    $("trace-panel").classList.remove("hidden");
    $("trace-title").textContent = `${r.test_id} · ${r.name} (${r.passed ? "PASS" : "FAIL"})`;
    $("trace-meta").innerHTML = `
      <div><strong>Settings:</strong><br><span class="mono">${esc(JSON.stringify(r.settings))}</span></div>
      <div><strong>Input:</strong><br>${esc(r.input_summary)}</div>
      <div><strong>Expected:</strong><br>${esc(r.expected)}</div>
      <div><strong>Observed:</strong><br>${esc(r.observed)}</div>
      <div><strong>Trace Ref:</strong><br><span class="mono">${esc(r.trace_ref)}</span></div>
    `;

    const tablesEl = $("trace-tables");
    tablesEl.innerHTML = "";
    if (r.summary_rows && r.summary_rows.length) {
      tablesEl.innerHTML += `<h3>Median Summary Rows</h3>${buildAutoTable(r.summary_rows)}`;
    }
    if (r.raw_runs && r.raw_runs.length) {
      tablesEl.innerHTML += `<h3>Raw Runs / Samples (${r.raw_runs.length})</h3>${buildAutoTable(r.raw_runs)}`;
    }

    const traceResp = await api(`/api/tests/trace/${encodeURIComponent(r.test_id)}`);
    $("trace-json").textContent = traceResp.ok ? JSON.stringify(traceResp.data, null, 2) : "Trace unavailable";
    $("trace-panel").scrollIntoView({ behavior: "smooth" });
  }

  function buildAutoTable(rows) {
    if (!rows.length) return "";
    const cols = Object.keys(rows[0]);
    const head = cols.map((c) => `<th>${esc(c)}</th>`).join("");
    const body = rows
      .map((row) => `<tr>${cols.map((c) => `<td class="mono">${esc(row[c])}</td>`).join("")}</tr>`)
      .join("");
    return `<div class="table-wrap" style="margin-bottom:12px"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
  }

  async function refreshTests() {
    const { ok, data } = await api("/api/tests");
    if (!ok) return;

    const runningTxt = data.running_test_id ? `Running ${data.running_test_id}... ` : "";
    $("test-summary").textContent =
      `${runningTxt}${data.passed} passed · ${data.failed} failed · ${data.not_run} not run (out of ${data.total_defined})` +
      (data.last_error ? ` · Last error: ${data.last_error}` : "");

    const busy = Boolean(data.running_test_id);
    $("btn-run-all").disabled = busy;
    $("btn-run-core").disabled = busy;
    $("btn-run-exp").disabled = busy;

    const tbody = $("tests-tbody");
    tbody.innerHTML = data.tests
      .map((t) => {
        const r = t.result;
        const dur = r ? `${r.duration_ms} ms` : "-";
        const obs = r ? r.observed : "Not executed yet";
        return `
          <tr>
            <td class="mono"><strong>${esc(t.id)}</strong></td>
            <td>${esc(t.category)}</td>
            <td>${esc(t.name)}</td>
            <td><span class="state-pill state-${esc(t.status)}">${esc(t.status)}</span></td>
            <td class="mono">${esc(dur)}</td>
            <td>${esc(obs)}</td>
            <td class="btn-row">
              <button class="btn sm primary" data-run="${esc(t.id)}" ${busy ? "disabled" : ""}>Run</button>
              <button class="btn sm outline" data-inspect="${esc(t.id)}" ${r ? "" : "disabled"}>Trace</button>
            </td>
          </tr>`;
      })
      .join("");

    tbody.querySelectorAll("[data-run]").forEach((b) => {
      b.addEventListener("click", () => runTests({ test_id: b.dataset.run }));
    });
    tbody.querySelectorAll("[data-inspect]").forEach((b) => {
      const item = data.tests.find((x) => x.id === b.dataset.inspect);
      b.addEventListener("click", () => inspectTest(item));
    });

    renderE26History(data.e26_history || []);
  }

  // ---------------- E26 Lab ----------------
  function syncE26Factors() {
    const base = $("e26-base").value;
    const list = E26_FACTORS[base] || [];
    const sel = $("e26-factor");
    sel.innerHTML = list.map((f) => `<option value="${esc(f.id)}">${esc(f.label)}</option>`).join("");
    if (list[0]) {
      $("e26-a").value = list[0].a;
      $("e26-b").value = list[0].b;
    }
  }
  $("e26-base").addEventListener("change", syncE26Factors);
  $("e26-factor").addEventListener("change", () => {
    const list = E26_FACTORS[$("e26-base").value] || [];
    const match = list.find((f) => f.id === $("e26-factor").value);
    if (match) {
      $("e26-a").value = match.a;
      $("e26-b").value = match.b;
    }
  });
  syncE26Factors();

  $("e26-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const res = await api("/api/e26/run", {
      method: "POST",
      body: JSON.stringify({
        base_test: $("e26-base").value,
        factor: $("e26-factor").value,
        value_a: parseInt($("e26-a").value, 10),
        value_b: parseInt($("e26-b").value, 10),
      }),
    });
    if (res.ok) {
      showBanner(`Started E26 comparison on ${$("e26-base").value}.`, true);
      refreshTests();
    } else {
      showBanner(res.data.error || "Could not start E26 run", false);
    }
  });

  function renderE26History(items) {
    const el = $("e26-results");
    if (!items.length) {
      el.innerHTML = `<div class="muted">No E26 runs recorded in this session yet.</div>`;
      return;
    }
    el.innerHTML = [...items]
      .reverse()
      .map(
        (x) => `
          <div class="e26-card">
            <div class="card-head" style="margin-bottom:6px">
              <strong>E26 · ${esc(x.base_test)} · factor=${esc(x.factor)}</strong>
              <span class="mono muted">${esc(x.trace_ref)}</span>
            </div>
            <div class="mono">
              Condition A (${esc(x.factor)}=${x.condition_a.factor_value}): ${esc(x.metric_name)} = <strong>${x.condition_a.measured}</strong><br>
              Condition B (${esc(x.factor)}=${x.condition_b.factor_value}): ${esc(x.metric_name)} = <strong>${x.condition_b.measured}</strong><br>
              Delta (B - A): <strong>${x.delta}</strong>
            </div>
            <div class="muted" style="margin-top:6px">A: ${esc(x.condition_a.observed)}<br>B: ${esc(x.condition_b.observed)}</div>
          </div>`
      )
      .join("");
  }

  // ---------------- Boot ----------------
  loadPresets();
  refreshState();
  refreshTests();
  connectSSE();
  stateTimer = setInterval(refreshState, 900);
  testTimer = setInterval(refreshTests, 1200);
})();
