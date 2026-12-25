(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;");

  let liveEvents = [];
  let latestState = null;
  let selectedJobId = null;
  let lastE26Sig = "";
  let stateTimer = null;
  let testTimer = null;
  let configSynced = false;

  const E26_FACTORS = {
    T19: [{ id: "iterations", label: "iterations per thread", a: 100, b: 400 }],
    T20: [{ id: "timeout_ms", label: "lock timeout (ms)", a: 100, b: 300 }],
    T21: [
      { id: "job_count", label: "job count (wave packing / efficiency)", a: 12, b: 16 },
      { id: "wait_ms", label: "W(n) wait duration (ms)", a: 100, b: 250 },
    ],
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

  async function copyText(text, label) {
    try {
      await navigator.clipboard.writeText(text);
      showBanner(`Copied ${label} to clipboard.`, true);
    } catch {
      showBanner("Clipboard unavailable in this browser context.", false);
    }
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
    let lastAcceptedId = null;
    for (let i = 0; i < batch; i++) {
      const tag = baseTag ? (batch > 1 ? `${baseTag}-${i + 1}` : baseTag) : null;
      const res = await api("/api/jobs", {
        method: "POST",
        body: JSON.stringify({ type, params, priority, client_tag: tag, resource_units: units }),
      });
      if (res.data.accepted) {
        accepted++;
        lastAcceptedId = res.data.record?.id || lastAcceptedId;
      } else {
        rejected++;
        lastReason = res.data.record?.reason || res.data.error || "Rejected";
      }
    }
    if (lastAcceptedId && batch === 1) {
      selectedJobId = lastAcceptedId;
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
    selectedJobId = null;
    $("job-inspector").classList.add("hidden");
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

  $("btn-close-job").addEventListener("click", () => {
    selectedJobId = null;
    $("job-inspector").classList.add("hidden");
  });
  $("btn-copy-job-json").addEventListener("click", () => copyText($("job-inspector-json").textContent, "Job JSON"));
  $("btn-copy-trace-json").addEventListener("click", () => copyText($("trace-json").textContent, "Trace JSON"));

  // ==================================================================
  // VISUAL RENDERERS (Gantt, Stepper, Event Timeline, Experiment Charts)
  // ==================================================================

  function renderEventTimelineHtml(events) {
    if (!events || !events.length) {
      return `<div class="empty-hint" style="padding:10px">No events recorded.</div>`;
    }
    return events
      .map((e) => {
        const name = String(e.event || "event");
        let cls = "";
        if (name.includes("fail") || name.includes("reject") || name.includes("timeout")) cls = "err";
        else if (name.includes("wait") || name.includes("pause") || name.includes("hold") || name.includes("shutdown")) cls = "warn";
        else if (name.includes("dispatch") || name.includes("ipc") || name.includes("lock")) cls = "info";

        const tags = [];
        if (e.job_id) tags.push(`job=${e.job_id}`);
        if (e.worker_id) tags.push(`worker=${e.worker_id}`);
        const d = e.details || {};
        Object.entries(d).forEach(([k, v]) => {
          if (v === null || v === undefined || v === "") return;
          const val = typeof v === "object" ? JSON.stringify(v) : String(v);
          tags.push(`${k}=${val.length > 70 ? val.slice(0, 67) + "..." : val}`);
        });

        const ts = e.monotonic_ms !== undefined ? `${Number(e.monotonic_ms).toFixed(1)} ms` : e.timestamp || "";
        return `
          <div class="ev-row">
            <span class="ev-ts">${esc(ts)}</span>
            <span><span class="ev-badge ${cls}">${esc(name)}</span></span>
            <span class="ev-msg">${esc(tags.join(" · "))}</span>
          </div>`;
      })
      .join("");
  }

  function renderWorkerGanttSvg(jobs, title = "Worker & Job Execution Timeline (Gantt)") {
    const valid = (jobs || []).filter((j) => j && typeof j.submitted_ms === "number");
    if (!valid.length) return "";

    const slice = valid.slice(-30);
    const workers = [...new Set(slice.map((j) => j.worker_id || "Queued"))].sort((a, b) =>
      a.localeCompare(b, undefined, { numeric: true })
    );

    const minT = Math.min(...slice.map((j) => j.submitted_ms));
    const maxT = Math.max(
      ...slice.map((j) => {
        if (typeof j.finished_ms === "number") return j.finished_ms;
        if (typeof j.started_ms === "number") return j.started_ms + 10;
        return j.submitted_ms + 10;
      }),
      minT + 1
    );
    const span = Math.max(1, maxT - minT);

    const W = 820;
    const leftPad = 62;
    const rightPad = 24;
    const topPad = 24;
    const rowH = 34;
    const chartW = W - leftPad - rightPad;
    const H = topPad + workers.length * rowH + 26;
    const xOf = (t) => leftPad + ((t - minT) / span) * chartW;

    let grid = "";
    const ticks = 5;
    for (let i = 0; i <= ticks; i++) {
      const ratio = i / ticks;
      const x = leftPad + ratio * chartW;
      const tVal = (minT + ratio * span).toFixed(0);
      grid += `<line x1="${x.toFixed(1)}" y1="${topPad - 4}" x2="${x.toFixed(1)}" y2="${H - 22}" stroke="#e2e8f0" stroke-dasharray="3,3"/>`;
      grid += `<text x="${x.toFixed(1)}" y="${H - 7}" text-anchor="middle" fill="#64748b" font-size="10" font-family="ui-monospace,monospace">${tVal} ms</text>`;
    }

    let lanes = "";
    workers.forEach((w, idx) => {
      const y = topPad + idx * rowH;
      lanes += `<rect x="${leftPad}" y="${y}" width="${chartW}" height="${rowH - 4}" rx="4" fill="${idx % 2 === 0 ? "#ffffff" : "#f1f5f9"}"/>`;
      lanes += `<text x="${leftPad - 8}" y="${y + 19}" text-anchor="end" fill="#0b2439" font-size="12" font-weight="700" font-family="ui-monospace,monospace">${esc(w)}</text>`;
    });

    let bars = "";
    slice.forEach((j) => {
      const wIdx = workers.indexOf(j.worker_id || "Queued");
      const y = topPad + wIdx * rowH;
      const xSub = xOf(j.submitted_ms);
      const xStart = typeof j.started_ms === "number" ? xOf(j.started_ms) : xSub;
      const xEnd =
        typeof j.finished_ms === "number"
          ? xOf(j.finished_ms)
          : typeof j.started_ms === "number"
          ? Math.max(xStart + 6, xOf(maxT))
          : xSub + 6;

      const label = j.client_tag ? `${j.id}(${j.client_tag})` : j.id;
      const tip = `${j.id} · ${j.type} · state=${j.state} · prio=${j.priority} · worker=${j.worker_id || "-"} · wait=${j.queue_wait_ms ?? "-"}ms · exec=${j.exec_ms ?? "-"}ms`;

      // Queue wait segment (amber thin bar)
      if (xStart - xSub >= 1.5) {
        bars += `<rect x="${xSub.toFixed(1)}" y="${y + 12}" width="${Math.max(2, xStart - xSub).toFixed(1)}" height="6" rx="2" fill="#f59e0b" opacity="0.8"><title>Wait: ${esc(tip)}</title></rect>`;
      }

      // Execution bar
      const fill = j.state === "Failed" ? "#dc2626" : j.state === "Running" ? "#0284c7" : j.state === "Queued" ? "#f59e0b" : "#0d9488";
      const barW = Math.max(4, xEnd - xStart);
      bars += `<g><title>${esc(tip)}</title><rect x="${xStart.toFixed(1)}" y="${y + 4}" width="${barW.toFixed(1)}" height="${rowH - 12}" rx="4" fill="${fill}" opacity="0.92"/>`;
      if (barW >= 34) {
        const text = barW >= 78 ? `${label} p${j.priority}` : label;
        bars += `<text x="${(xStart + 5).toFixed(1)}" y="${y + 19}" fill="#ffffff" font-size="10" font-weight="700" font-family="ui-monospace,monospace">${esc(text.slice(0, Math.floor(barW / 6.2)))}</text>`;
      }
      bars += `</g>`;
    });

    return `
      <div class="visual-box">
        <h4>
          <span>${esc(title)} (${slice.length} job${slice.length === 1 ? "" : "s"}${valid.length > 30 ? `, latest 30 of ${valid.length}` : ""})</span>
          <span class="legend-row">
            <span class="legend-item"><span class="swatch" style="background:#f59e0b"></span>Queue wait</span>
            <span class="legend-item"><span class="swatch" style="background:#0d9488"></span>Completed</span>
            <span class="legend-item"><span class="swatch" style="background:#0284c7"></span>Running</span>
            <span class="legend-item"><span class="swatch" style="background:#dc2626"></span>Failed</span>
          </span>
        </h4>
        <svg class="svg-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title)}">${grid}${lanes}${bars}</svg>
      </div>`;
  }

  function renderJobVisualInspector(job) {
    if (!job) return;
    $("job-inspector").classList.remove("hidden");
    const tagPart = job.client_tag ? ` · tag=${job.client_tag}` : "";
    $("job-inspector-title").textContent = `Job ${job.id} (${job.type}${tagPart}) · ${job.state}`;

    const isFail = job.state === "Failed";
    const isDone = job.state === "Completed" || isFail;
    const waitMs = Math.max(0, Number(job.queue_wait_ms || 0));
    const execMs = Math.max(0, Number(job.exec_ms || 0));
    const totalMs = Math.max(0.01, waitMs + execMs);
    const waitPct = Math.round((waitMs / totalMs) * 100);
    const execPct = 100 - waitPct;

    let extraHtml = "";
    const res = job.result && typeof job.result === "object" ? job.result : null;
    if (job.type === "ipc_sum" && res) {
      extraHtml = renderIpcCards([job]);
    } else if (job.type === "lock_pair" && res) {
      extraHtml = `
        <div class="visual-box" style="margin-top:10px">
          <h4>Canonical Lock Ordering Proof</h4>
          <div class="ipc-flow">
            <span class="pid-box">Requested: ${esc((res.requested_order || []).join(" -> "))}</span>
            <span class="pipe-arrow">&rarr;</span>
            <span class="pid-box" style="background:#dff5ec;border-color:#6ee7b7">Acquired: ${esc((res.acquired_order || []).join(" -> "))}</span>
            <span class="pid-box">Hold: ${esc(res.hold_ms)} ms</span>
          </div>
        </div>`;
    }

    $("job-inspector-visual").innerHTML = `
      <div class="stepper">
        <div class="step-node wait">
          <div class="step-title">1. Queued</div>
          <div class="step-detail">t = ${esc(job.submitted_ms)} ms · prio=${job.priority}${job.resource_units ? ` · units=${job.resource_units}` : ""}</div>
          <div class="step-detail">params=${esc(JSON.stringify(job.params))}</div>
        </div>
        <div class="step-node run">
          <div class="step-title">2. Running</div>
          <div class="step-detail">${job.worker_id ? `worker=${esc(job.worker_id)} (TID ${esc(job.worker_tid)})` : "Waiting in queue"}</div>
          <div class="step-detail">start=${job.started_ms ?? "-"} ms · queue_wait=${job.queue_wait_ms ?? "-"} ms</div>
        </div>
        <div class="step-node ${isFail ? "fail" : isDone ? "ok" : ""}">
          <div class="step-title">3. ${esc(isDone ? job.state : "Pending")}</div>
          <div class="step-detail">finish=${job.finished_ms ?? "-"} ms · exec=${job.exec_ms ?? "-"} ms</div>
          <div class="step-detail">${esc(job.error ? `error=${job.error}` : res ? JSON.stringify(res) : "-")}</div>
        </div>
      </div>
      <div class="visual-box">
        <h4><span>Lifecycle Time Breakdown</span><span class="mono">Total: ${(waitMs + execMs).toFixed(2)} ms</span></h4>
        <div class="timing-bar">
          ${waitMs > 0 ? `<div class="timing-seg wait" style="width:${Math.max(8, waitPct)}%">Wait ${waitMs.toFixed(1)} ms</div>` : ""}
          ${execMs > 0 ? `<div class="timing-seg exec ${isFail ? "fail" : ""}" style="width:${Math.max(12, execPct)}%">Exec ${execMs.toFixed(1)} ms</div>` : ""}
        </div>
      </div>
      ${extraHtml}
    `;

    const allEvents = (latestState && latestState.events) || liveEvents;
    const jobEvents = allEvents.filter((e) => e.job_id === job.id);
    $("job-inspector-events").innerHTML = renderEventTimelineHtml(jobEvents);
    $("job-inspector-json").textContent = JSON.stringify(job, null, 2);
  }

  function renderIpcCards(jobs) {
    const ipcJobs = (jobs || []).filter((j) => j && j.type === "ipc_sum" && j.result && typeof j.result === "object");
    if (!ipcJobs.length) return "";
    const cards = ipcJobs
      .map((j) => {
        const r = j.result;
        const fail = j.state === "Failed";
        return `
          <div class="ipc-card ${fail ? "fail" : ""}">
            <div style="display:flex;justify-content:space-between;align-items:center">
              <strong class="mono">${esc(j.id)}${j.client_tag ? ` (${esc(j.client_tag)})` : ""}</strong>
              <span class="state-pill state-${esc(j.state)}">${esc(j.state)} · exit ${esc(r.exit_code)}</span>
            </div>
            <div class="ipc-flow">
              <span class="pid-box">Parent PID ${esc(r.parent_pid)}</span>
              <span class="pipe-arrow">&harr; pipes &harr;</span>
              <span class="pid-box">Child PID ${esc(r.child_pid)}</span>
              <span class="pipe-arrow">&rarr;</span>
              <span class="pid-box">${fail ? "stderr / reaped" : `sum = ${esc(r.reply)}`}</span>
            </div>
          </div>`;
      })
      .join("");
    return `<div class="visual-box"><h4>Child-Process IPC Channel (Parent &harr; Anonymous Pipes &harr; Helper)</h4><div class="ipc-grid">${cards}</div></div>`;
  }

  function renderBudgetChartSvg(history, limit, unit) {
    if (!history || !history.length || !limit) return "";
    const pts = [{ monotonic_ms: 0, used: 0, event: "start" }, ...history];
    const maxT = Math.max(...pts.map((p) => p.monotonic_ms), 1);
    const W = 760, H = 180, lp = 48, rp = 20, tp = 20, bp = 28;
    const cw = W - lp - rp, ch = H - tp - bp;
    const xOf = (t) => lp + (t / maxT) * cw;
    const yOf = (u) => tp + ch - (u / (limit * 1.15)) * ch;

    let d = `M ${xOf(0).toFixed(1)} ${yOf(0).toFixed(1)}`;
    let prevU = 0;
    pts.forEach((p) => {
      const x = xOf(p.monotonic_ms);
      d += ` L ${x.toFixed(1)} ${yOf(prevU).toFixed(1)} L ${x.toFixed(1)} ${yOf(p.used).toFixed(1)}`;
      prevU = p.used;
    });
    const areaD = `${d} L ${xOf(maxT).toFixed(1)} ${yOf(0).toFixed(1)} Z`;
    const capY = yOf(limit).toFixed(1);

    const dots = pts
      .slice(1)
      .map(
        (p) =>
          `<circle cx="${xOf(p.monotonic_ms).toFixed(1)}" cy="${yOf(p.used).toFixed(1)}" r="4" fill="#007364"><title>${esc(p.event)} ${esc(p.job_id || "")}: ${p.used}/${limit} ${esc(unit)} @ ${p.monotonic_ms}ms</title></circle>`
      )
      .join("");

    return `
      <div class="visual-box">
        <h4><span>Resource Budget Usage Over Time (Cap = ${limit} ${esc(unit)})</span><span class="mono">Final usage = ${pts[pts.length - 1].used} ${esc(unit)}</span></h4>
        <svg class="svg-chart" viewBox="0 0 ${W} ${H}">
          <line x1="${lp}" y1="${capY}" x2="${W - rp}" y2="${capY}" stroke="#dc2626" stroke-width="1.5" stroke-dasharray="5,4"/>
          <text x="${W - rp}" y="${Number(capY) - 4}" text-anchor="end" fill="#dc2626" font-size="10" font-family="ui-monospace,monospace">Limit: ${limit} ${esc(unit)}</text>
          <line x1="${lp}" y1="${yOf(0).toFixed(1)}" x2="${W - rp}" y2="${yOf(0).toFixed(1)}" stroke="#94a3b8"/>
          <text x="${lp - 6}" y="${yOf(0) + 3}" text-anchor="end" fill="#64748b" font-size="10" font-family="ui-monospace,monospace">0</text>
          <text x="${lp - 6}" y="${Number(capY) + 3}" text-anchor="end" fill="#dc2626" font-size="10" font-family="ui-monospace,monospace">${limit}</text>
          <path d="${areaD}" fill="#0d9488" opacity="0.16"/>
          <path d="${d}" fill="none" stroke="#007364" stroke-width="2.5"/>
          ${dots}
        </svg>
      </div>`;
  }

  function renderWaitBenchmarkCharts(summaryRows) {
    if (!summaryRows || !summaryRows.length) return "";
    const barChart = (title, field, unit, color) => {
      const maxV = Math.max(...summaryRows.map((r) => Number(r[field] || 0)), 0.001);
      const W = 380, H = 185, lp = 44, rp = 16, tp = 26, bp = 30;
      const cw = W - lp - rp, ch = H - tp - bp;
      const bw = Math.min(54, (cw / summaryRows.length) * 0.58);
      const gap = cw / summaryRows.length;
      const bars = summaryRows
        .map((r, i) => {
          const val = Number(r[field] || 0);
          const bh = (val / maxV) * ch;
          const x = lp + i * gap + (gap - bw) / 2;
          const y = tp + ch - bh;
          return `
            <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="4" fill="${color}"/>
            <text x="${(x + bw / 2).toFixed(1)}" y="${(y - 5).toFixed(1)}" text-anchor="middle" fill="#0b2439" font-size="11" font-weight="700" font-family="ui-monospace,monospace">${val}${esc(unit)}</text>
            <text x="${(x + bw / 2).toFixed(1)}" y="${H - 10}" text-anchor="middle" fill="#475569" font-size="11" font-family="ui-monospace,monospace">W=${r.workers}</text>`;
        })
        .join("");
      return `
        <div class="visual-box">
          <h4>${esc(title)}</h4>
          <svg class="svg-chart" viewBox="0 0 ${W} ${H}">
            <line x1="${lp}" y1="${tp + ch}" x2="${W - rp}" y2="${tp + ch}" stroke="#cbd5e1"/>
            ${bars}
          </svg>
        </div>`;
    };
    return `
      <div class="compare-grid">
        ${barChart("Median Elapsed Time (lower is faster)", "median_elapsed_s", "s", "#0284c7")}
        ${barChart("Median Throughput (higher is faster)", "median_throughput_jobs_per_s", " j/s", "#007364")}
        ${barChart("Median Mean Queue Wait", "median_mean_queue_wait_ms", "ms", "#d97706")}
      </div>`;
  }

  function renderT22Charts(summaryRows) {
    if (!summaryRows || !summaryRows.length) return "";
    const maxV = Math.max(...summaryRows.flatMap((r) => [Number(r.median_elapsed_s || 0), Number(r.median_process_cpu_s || 0)]), 0.001);
    const W = 760, H = 205, lp = 50, rp = 20, tp = 26, bp = 40;
    const cw = W - lp - rp, ch = H - tp - bp;
    const groupW = cw / summaryRows.length;
    const bw = Math.min(40, groupW * 0.3);

    const groups = summaryRows
      .map((r, i) => {
        const cx = lp + i * groupW + groupW / 2;
        const h1 = (Number(r.median_elapsed_s) / maxV) * ch;
        const h2 = (Number(r.median_process_cpu_s) / maxV) * ch;
        const y1 = tp + ch - h1;
        const y2 = tp + ch - h2;
        const lbl = `${r.workload === "cpu_locked_inc" ? "CPU Lock" : "File fsync"} (W=${r.workers})`;
        return `
          <rect x="${(cx - bw - 3).toFixed(1)}" y="${y1.toFixed(1)}" width="${bw.toFixed(1)}" height="${h1.toFixed(1)}" rx="3" fill="#0284c7"/>
          <text x="${(cx - bw / 2 - 3).toFixed(1)}" y="${(y1 - 4).toFixed(1)}" text-anchor="middle" fill="#075985" font-size="10" font-family="ui-monospace,monospace">${r.median_elapsed_s}s</text>
          <rect x="${(cx + 3).toFixed(1)}" y="${y2.toFixed(1)}" width="${bw.toFixed(1)}" height="${h2.toFixed(1)}" rx="3" fill="#d97706"/>
          <text x="${(cx + bw / 2 + 3).toFixed(1)}" y="${(y2 - 4).toFixed(1)}" text-anchor="middle" fill="#92400e" font-size="10" font-family="ui-monospace,monospace">${r.median_process_cpu_s}s</text>
          <text x="${cx.toFixed(1)}" y="${H - 12}" text-anchor="middle" fill="#0b2439" font-size="11" font-weight="600">${esc(lbl)}</text>`;
      })
      .join("");

    return `
      <div class="visual-box">
        <h4>
          <span>CPU Locked Increments vs fsync File I/O (Wall Elapsed vs Process CPU)</span>
          <span class="legend-row">
            <span class="legend-item"><span class="swatch" style="background:#0284c7"></span>Wall elapsed (s)</span>
            <span class="legend-item"><span class="swatch" style="background:#d97706"></span>Process CPU (s)</span>
          </span>
        </h4>
        <svg class="svg-chart" viewBox="0 0 ${W} ${H}">
          <line x1="${lp}" y1="${tp + ch}" x2="${W - rp}" y2="${tp + ch}" stroke="#cbd5e1"/>
          ${groups}
        </svg>
      </div>`;
  }

  function renderT25Charts(samples) {
    if (!samples || !samples.length) return "";
    const lineChart = (title, field, unit, color) => {
      const vals = samples.map((s) => Number(s[field] || 0));
      const minV = field === "rss_mib" ? Math.max(0, Math.min(...vals) * 0.9) : 0;
      const maxV = Math.max(...vals, minV + 1);
      const W = 380, H = 175, lp = 48, rp = 16, tp = 20, bp = 28;
      const cw = W - lp - rp, ch = H - tp - bp;
      const xOf = (i) => lp + (samples.length > 1 ? (i / (samples.length - 1)) * cw : cw / 2);
      const yOf = (v) => tp + ch - ((v - minV) / (maxV - minV)) * ch;

      // Shade "during" phase
      const dStart = samples.findIndex((s) => s.phase === "during");
      let dEnd = -1;
      samples.forEach((s, i) => { if (s.phase === "during") dEnd = i; });
      const shade =
        dStart >= 0 && dEnd >= dStart
          ? `<rect x="${xOf(dStart).toFixed(1)}" y="${tp}" width="${Math.max(8, xOf(dEnd) - xOf(dStart)).toFixed(1)}" height="${ch}" fill="#e0f2fe" opacity="0.65"/>`
          : "";

      const pts = samples.map((s, i) => `${xOf(i).toFixed(1)},${yOf(Number(s[field] || 0)).toFixed(1)}`).join(" ");
      const dots = samples
        .map((s, i) => {
          const v = Number(s[field] || 0);
          return `<circle cx="${xOf(i).toFixed(1)}" cy="${yOf(v).toFixed(1)}" r="3.5" fill="${color}"><title>${esc(s.phase)} @ ${s.monotonic_ms}ms: ${v} ${esc(unit)}</title></circle>`;
        })
        .join("");
      return `
        <div class="visual-box">
          <h4><span>${esc(title)}</span><span class="mono">Peak: ${Math.max(...vals).toFixed(2)} ${esc(unit)}</span></h4>
          <svg class="svg-chart" viewBox="0 0 ${W} ${H}">
            ${shade}
            <line x1="${lp}" y1="${tp + ch}" x2="${W - rp}" y2="${tp + ch}" stroke="#cbd5e1"/>
            <text x="${lp - 5}" y="${tp + 6}" text-anchor="end" fill="#64748b" font-size="9" font-family="ui-monospace,monospace">${maxV.toFixed(1)}</text>
            <text x="${lp - 5}" y="${tp + ch}" text-anchor="end" fill="#64748b" font-size="9" font-family="ui-monospace,monospace">${minV.toFixed(1)}</text>
            <polyline fill="none" stroke="${color}" stroke-width="2.2" points="${pts}"/>
            ${dots}
            <text x="${lp + cw / 2}" y="${H - 8}" text-anchor="middle" fill="#64748b" font-size="10">Shaded region = during workload (${samples.length} samples)</text>
          </svg>
        </div>`;
    };
    return `<div class="compare-grid">${lineChart("Process CPU %", "cpu_percent", "%", "#0284c7")}${lineChart("Resident Memory (RSS)", "rss_mib", "MiB", "#007364")}</div>`;
  }

  function renderTraceVisuals(r, traceData) {
    const blocks = [];
    const td = traceData || {};

    // 1. Extract jobs list regardless of test trace shape
    let jobs = [];
    if (Array.isArray(td.jobs)) jobs = td.jobs;
    else if (td.job && typeof td.job === "object") jobs = [td.job];
    else if (Array.isArray(td.phase2_jobs)) jobs = td.phase2_jobs;
    else if (Array.isArray(td.sample_jobs)) jobs = td.sample_jobs;

    const rejections = Array.isArray(td.rejections) ? td.rejections : [];

    // 2. Quick Visual KPI strip
    const kpis = [];
    kpis.push({ label: "Verdict", val: r.passed ? "PASS" : "FAIL" });
    kpis.push({ label: "Duration", val: `${r.duration_ms} ms` });
    if (jobs.length) {
      const okCount = jobs.filter((j) => j.state === "Completed").length;
      const failCount = jobs.filter((j) => j.state === "Failed").length;
      const workers = [...new Set(jobs.map((j) => j.worker_id).filter(Boolean))];
      kpis.push({ label: "Jobs (OK / Fail)", val: `${okCount} / ${failCount}` });
      kpis.push({ label: "Workers Used", val: workers.length ? workers.join(", ") : "-" });
    }
    if (rejections.length) kpis.push({ label: "Rejected", val: `${rejections.length} (${rejections[0].code})` });
    if (td.peak_running !== undefined) kpis.push({ label: "Peak Running", val: String(td.peak_running) });
    if (td.run_values) kpis.push({ label: "Counter Runs", val: td.run_values.join(", ") });
    if (td.lost_updates !== undefined) kpis.push({ label: "Lost Updates", val: `${td.lost_updates} (unlocked)` });
    if (td.record_count !== undefined) kpis.push({ label: "Valid JSONL Lines", val: String(td.record_count) });

    blocks.push(
      `<div class="visual-kpi-row">${kpis.map((k) => `<div class="v-kpi"><span>${esc(k.label)}</span><strong>${esc(k.val)}</strong></div>`).join("")}</div>`
    );

    // 3. Test-specific visual proofs
    if (r.test_id === "T07" && td.first_wakeup) {
      blocks.push(`
        <div class="visual-box">
          <h4>Blocking Condition Wait Timeline (Zero Polling Proof)</h4>
          <div class="stepper">
            <div class="step-node wait"><div class="step-title">1. worker_wait_enter</div><div class="step-detail">${esc(td.mechanism)}</div></div>
            <div class="step-node run"><div class="step-title">2. 3s Idle Window</div><div class="step-detail">wakeups_during_idle = ${esc(td.wakeups_during_3s_idle)} · blocked = ${esc(td.first_wakeup.details?.idle_wait_ms)} ms</div></div>
            <div class="step-node ok"><div class="step-title">3. worker_wakeup</div><div class="step-detail">reason = ${esc(td.first_wakeup.details?.wake_reason)}</div></div>
          </div>
        </div>`);
    }

    if (r.test_id === "T08" && td.client_counts) {
      const c1 = td.client_counts.C1 ?? 0;
      const c2 = td.client_counts.C2 ?? 0;
      const missing = (td.missing_tags || []).length;
      const dupes = (td.duplicate_job_ids || []).length;
      blocks.push(`
        <div class="visual-box">
          <h4>Concurrent 2-Client Submission Into Engine Queue (100 Distinct Tags)</h4>
          <div class="stepper">
            <div class="step-node wait"><div class="step-title">Client C1 &amp; C2 Submitters</div><div class="step-detail">C1=${esc(c1)}/50 · C2=${esc(c2)}/50 · interleavings=${esc(td.client_interleavings ?? 0)}</div></div>
            <div class="step-node run"><div class="step-title">Engine Pool Execution</div><div class="step-detail">${esc(jobs.length)} jobs queued &amp; completed on engine worker(s)</div></div>
            <div class="step-node ok"><div class="step-title">Tag Integrity Check</div><div class="step-detail">${esc(td.completed_distinct_tags)}/100 matched · missing=${esc(missing)} · duplicates=${esc(dupes)}</div></div>
          </div>
        </div>`);
    }

    if (r.test_id === "T19" && td.unlocked_final !== undefined) {
      const exp = (td.iterations_per_thread || 100) * 2;
      const uPct = Math.round((td.unlocked_final / exp) * 100);
      const lPct = Math.round((td.locked_final / exp) * 100);
      blocks.push(`
        <div class="visual-box">
          <h4>Race Condition: Unlocked (Barrier-Aligned) vs threading.Lock</h4>
          <div class="race-bar-wrap">
            <div class="race-bar-head"><span>Unlocked Run</span><span>${td.unlocked_final} / ${exp} (${td.lost_updates} lost updates)</span></div>
            <div class="race-track"><div class="race-fill unlocked" style="width:${uPct}%">${td.unlocked_final} saved</div></div>
          </div>
          <div class="race-bar-wrap" style="margin-bottom:0">
            <div class="race-bar-head"><span>Locked Run (threading.Lock)</span><span>${td.locked_final} / ${exp} (0 lost updates)</span></div>
            <div class="race-track"><div class="race-fill locked" style="width:${lPct}%">${td.locked_final} saved (exact)</div></div>
          </div>
        </div>`);
    }

    if (r.test_id === "T20" && Array.isArray(td.phase1_timeouts)) {
      const tList = td.phase1_timeouts.map((t) => `${t.actor} held ${t.held}, waited ${t.waited_ms} ms for ${t.wanted}`).join("<br>");
      blocks.push(`
        <div class="visual-box">
          <h4>Deadlock Phase 1 (Circular Wait + Timeout) vs Phase 2 (Global Lock Order)</h4>
          <div class="compare-grid">
            <div class="ipc-card fail">
              <strong>Phase 1 · Opposite Lock Order (A&rarr;B vs B&rarr;A)</strong>
              <div class="step-detail" style="margin-top:6px">Barrier aligned both after 1st lock &rarr; circular wait broken by ${esc(td.timeout_ms)} ms timeout:<br>${tList}</div>
            </div>
            <div class="ipc-card">
              <strong>Phase 2 · Canonical Global Order (Always A &rarr; B)</strong>
              <div class="step-detail" style="margin-top:6px">Both jobs reordered to A &rarr; B and completed cleanly (0 timeouts, 0 deadlocks).</div>
            </div>
          </div>
        </div>`);
    }

    if (Array.isArray(td.budget_history) && td.budget_history.length) {
      const limit = td.budget_mib || r.settings?.resource_budget || 4;
      const unit = r.settings?.budget_unit || (td.budget_mib ? "MiB" : "units");
      blocks.push(renderBudgetChartSvg(td.budget_history, limit, unit));
    }

    if ((r.test_id === "T17" || r.test_id === "T21") && r.summary_rows?.length) {
      blocks.push(renderWaitBenchmarkCharts(r.summary_rows));
    }

    if (r.test_id === "T22" && r.summary_rows?.length) {
      blocks.push(renderT22Charts(r.summary_rows));
    }

    if (r.test_id === "T25" && Array.isArray(td.samples)) {
      blocks.push(renderT25Charts(td.samples));
    }

    // 4. IPC Process Cards (T14, T15, T24)
    const ipcHtml = renderIpcCards(jobs);
    if (ipcHtml) blocks.push(ipcHtml);

    // 5. Worker Gantt Chart whenever jobs exist
    if (jobs.length) {
      blocks.push(renderWorkerGanttSvg(jobs, `${r.test_id} Worker & Job Gantt Timeline`));
    }

    // 6. Rejections visual strip
    if (rejections.length) {
      blocks.push(`
        <div class="visual-box">
          <h4>Rejected Requests (${rejections.length})</h4>
          ${rejections
            .map(
              (rj) =>
                `<div class="ev-row"><span class="ev-ts">${esc(rj.id)}</span><span><span class="ev-badge err">${esc(rj.code)}</span></span><span class="ev-msg">${esc(rj.reason)} · params=${esc(JSON.stringify(rj.params))}</span></div>`
            )
            .join("")}
        </div>`);
    }

    return blocks.join("");
  }

  // ---------------- Live State Rendering ----------------
  function renderState(st) {
    latestState = st;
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
        const cur = w.current_job_id
          ? `Running ${esc(w.current_job_id)}`
          : w.state === "idle_blocked"
          ? "Blocked on Condition.wait()"
          : esc(w.state);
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

    // Live Gantt chart
    const ganttBox = $("live-gantt");
    if (st.jobs.length) {
      ganttBox.className = "";
      ganttBox.innerHTML = renderWorkerGanttSvg(st.jobs, "Live Worker Execution Timeline");
    } else {
      ganttBox.className = "visual-box empty-hint";
      ganttBox.textContent = "Submit a job to see the worker timeline.";
    }

    // Job History (newest first, clickable)
    const jobsBody = $("jobs-tbody");
    const jobsRev = [...st.jobs].reverse().slice(0, 80);
    jobsBody.innerHTML = jobsRev.length
      ? jobsRev
          .map((j) => {
            const out = j.error ? `ERR: ${j.error}` : j.result ? JSON.stringify(j.result) : "";
            const sel = j.id === selectedJobId ? "selected-row" : "";
            return `
              <tr class="clickable-row ${sel}" data-job-id="${esc(j.id)}">
                <td class="mono"><strong>${esc(j.id)}</strong></td>
                <td class="mono">${esc(j.type)}</td>
                <td class="mono">${esc(j.client_tag ?? "-")}</td>
                <td>${j.priority}</td>
                <td>${j.resource_units || "-"}</td>
                <td><span class="state-pill state-${esc(j.state)}">${esc(j.state)}</span></td>
                <td class="mono">${esc(j.worker_id ?? "-")}</td>
                <td class="mono">${j.queue_wait_ms ?? "-"}</td>
                <td class="mono">${j.exec_ms ?? "-"}</td>
                <td class="mono">${esc(out.slice(0, 110))}</td>
                <td><button type="button" class="btn sm outline">Visual</button></td>
              </tr>`;
          })
          .join("")
      : `<tr><td colspan="11" class="muted">No accepted jobs yet.</td></tr>`;

    jobsBody.querySelectorAll("tr[data-job-id]").forEach((row) => {
      row.addEventListener("click", () => {
        selectedJobId = row.dataset.jobId;
        const job = st.jobs.find((x) => x.id === selectedJobId);
        if (job) {
          renderJobVisualInspector(job);
          $("job-inspector").scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
      });
    });

    if (selectedJobId) {
      const activeJob = st.jobs.find((x) => x.id === selectedJobId);
      if (activeJob) renderJobVisualInspector(activeJob);
    }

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

  function renderSettingsPills(obj) {
    if (!obj || typeof obj !== "object") return esc(String(obj ?? "-"));
    const entries = Object.entries(obj).map(([k, v]) => {
      const val = Array.isArray(v) ? `[${v.join(", ")}]` : typeof v === "object" && v !== null ? JSON.stringify(v) : String(v);
      return `<span class="kv-pill">${esc(k)}=${esc(val)}</span>`;
    });
    return `<div class="kv-pills">${entries.join("")}</div>`;
  }

  async function inspectTest(testItem) {
    const r = testItem.result;
    if (!r) return;
    $("trace-panel").classList.remove("hidden");
    $("trace-title").textContent = `${r.test_id} · ${r.name} (${r.passed ? "PASS" : "FAIL"})`;
    $("trace-meta").innerHTML = `
      <div class="trace-meta-item"><strong>Settings</strong>${renderSettingsPills(r.settings)}</div>
      <div class="trace-meta-item"><strong>Input</strong>${esc(r.input_summary)}</div>
      <div class="trace-meta-item"><strong>Expected</strong>${esc(r.expected)}</div>
      <div class="trace-meta-item"><strong>Observed</strong>${esc(r.observed)}</div>
      <div class="trace-meta-item"><strong>Trace Ref</strong><span class="mono">${esc(r.trace_ref)}</span></div>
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
    const traceData = traceResp.ok ? traceResp.data : null;

    $("trace-visuals").innerHTML = renderTraceVisuals(r, traceData);

    // Pick best event array from trace for the visual timeline
    let traceEvents = [];
    if (traceData) {
      traceEvents =
        traceData.events ||
        traceData.events_run3 ||
        traceData.events_tail ||
        traceData.events_sample ||
        [...(traceData.phase1_events || []), ...(traceData.phase2_events || [])];
    }
    if (!traceEvents.length && Array.isArray(r.trace_excerpt)) {
      traceEvents = r.trace_excerpt;
    }
    $("trace-events").innerHTML = renderEventTimelineHtml(traceEvents.slice(-80));
    $("trace-json").textContent = traceData ? JSON.stringify(traceData, null, 2) : "Trace unavailable";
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
    if ($("btn-e26-run")) $("btn-e26-run").disabled = busy;
    const e26Status = $("e26-status");
    if (e26Status) {
      if (data.running_test_id && data.running_test_id.startsWith("E26-")) {
        e26Status.textContent = `Running ${data.running_test_id} (Condition A then Condition B)... this can take 10–35 seconds for multi-trial scaling benchmarks.`;
        e26Status.classList.remove("hidden");
      } else {
        e26Status.classList.add("hidden");
      }
    }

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
            <td>
              <div class="btn-row nowrap">
                <button class="btn sm primary" data-run="${esc(t.id)}" ${busy ? "disabled" : ""}>Run</button>
                <button class="btn sm outline" data-inspect="${esc(t.id)}" ${r ? "" : "disabled"}>Visual + JSON</button>
              </div>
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

  function renderE26ComparisonChart(x) {
    const ca = x.condition_a || {};
    const cb = x.condition_b || {};
    const sa = ca.summary_rows || [];
    const sb = cb.summary_rows || [];

    // T21: Grouped SVG charts across 1, 2, 4, 8 workers for Elapsed Time & Parallel Efficiency %
    if (x.base_test === "T21" && sa.length && sb.length) {
      const grouped = (title, field, unit) => {
        const maxV = Math.max(
          ...sa.map((r) => Number(r[field] || 0)),
          ...sb.map((r) => Number(r[field] || 0)),
          field === "efficiency_pct" ? 105 : 0.1
        );
        const W = 400, H = 195, lp = 44, rp = 16, tp = 26, bp = 32;
        const cw = W - lp - rp, ch = H - tp - bp;
        const gw = cw / sa.length;
        const bw = Math.min(28, gw * 0.34);

        const bars = sa
          .map((ra, i) => {
            const rb = sb[i] || {};
            const va = Number(ra[field] || 0);
            const vb = Number(rb[field] || 0);
            const ha = (va / maxV) * ch;
            const hb = (vb / maxV) * ch;
            const cx = lp + i * gw + gw / 2;
            const ya = tp + ch - ha;
            const yb = tp + ch - hb;
            return `
              <rect x="${(cx - bw - 2).toFixed(1)}" y="${ya.toFixed(1)}" width="${bw.toFixed(1)}" height="${ha.toFixed(1)}" rx="3" fill="#0284c7"/>
              <text x="${(cx - bw / 2 - 2).toFixed(1)}" y="${(ya - 4).toFixed(1)}" text-anchor="middle" fill="#075985" font-size="9" font-weight="700" font-family="ui-monospace,monospace">${va}${esc(unit)}</text>
              <rect x="${(cx + 2).toFixed(1)}" y="${yb.toFixed(1)}" width="${bw.toFixed(1)}" height="${hb.toFixed(1)}" rx="3" fill="#007364"/>
              <text x="${(cx + bw / 2 + 2).toFixed(1)}" y="${(yb - 4).toFixed(1)}" text-anchor="middle" fill="#065f46" font-size="9" font-weight="700" font-family="ui-monospace,monospace">${vb}${esc(unit)}</text>
              <text x="${cx.toFixed(1)}" y="${H - 10}" text-anchor="middle" fill="#0b2439" font-size="11" font-weight="700" font-family="ui-monospace,monospace">W=${ra.workers}</text>`;
          })
          .join("");

        return `
          <div class="visual-box">
            <h4>
              <span>${esc(title)}</span>
              <span class="legend-row">
                <span class="legend-item"><span class="swatch" style="background:#0284c7"></span>A (${esc(ca.factor_value)})</span>
                <span class="legend-item"><span class="swatch" style="background:#007364"></span>B (${esc(cb.factor_value)})</span>
              </span>
            </h4>
            <svg class="svg-chart" viewBox="0 0 ${W} ${H}">
              <line x1="${lp}" y1="${tp + ch}" x2="${W - rp}" y2="${tp + ch}" stroke="#cbd5e1"/>
              ${bars}
            </svg>
          </div>`;
      };
      return `
        <div class="chart-grid">
          ${grouped("Parallel Efficiency (%) across 1, 2, 4, 8 Workers", "efficiency_pct", "%")}
          ${grouped("Speedup (x vs 1 Worker) across 1, 2, 4, 8 Workers", "speedup_vs_1w", "x")}
          ${grouped("Median Elapsed Time (s)", "median_elapsed_s", "s")}
        </div>`;
    }

    // Generic side-by-side two-condition visual bar comparison for T19, T20, T22, T23, T24, T25
    const va = Number(ca.measured || 0);
    const vb = Number(cb.measured || 0);
    const maxV = Math.max(Math.abs(va), Math.abs(vb), 0.001);
    const pctA = Math.max(6, Math.round((Math.abs(va) / maxV) * 100));
    const pctB = Math.max(6, Math.round((Math.abs(vb) / maxV) * 100));
    return `
      <div class="visual-box">
        <h4>Headline Metric Comparison: ${esc(x.metric_name)} (${esc(x.metric_unit || "")})</h4>
        <div class="race-bar-wrap">
          <div class="race-bar-head"><span>Condition A (${esc(x.factor)}=${esc(ca.factor_value)} ${esc(x.factor_unit || "")})</span><span>${va} ${esc(x.metric_unit || "")}</span></div>
          <div class="race-track" style="background:#e2e8f0"><div class="race-fill" style="width:${pctA}%;background:#0284c7">${va} ${esc(x.metric_unit || "")}</div></div>
        </div>
        <div class="race-bar-wrap" style="margin-bottom:0">
          <div class="race-bar-head"><span>Condition B (${esc(x.factor)}=${esc(cb.factor_value)} ${esc(x.factor_unit || "")})</span><span>${vb} ${esc(x.metric_unit || "")}</span></div>
          <div class="race-track" style="background:#e2e8f0"><div class="race-fill" style="width:${pctB}%;background:#007364">${vb} ${esc(x.metric_unit || "")}</div></div>
        </div>
      </div>`;
  }

  function renderE26History(items) {
    const el = $("e26-results");
    if (!items.length) {
      if (lastE26Sig !== "__empty__") {
        lastE26Sig = "__empty__";
        el.innerHTML = `<div class="muted">No E26 runs recorded in this session yet. Pick a base experiment (T19–T25) and click Run Two-Condition Experiment.</div>`;
      }
      return;
    }

    const sig = items.map((x) => x.run_id || x.timestamp).join("|");
    if (sig === lastE26Sig) return;
    lastE26Sig = sig;

    el.innerHTML = [...items]
      .reverse()
      .map((x, idx) => {
        const rid = x.run_id || "";
        const ca = x.condition_a || {};
        const cb = x.condition_b || {};
        const mUnit = x.metric_unit ? ` ${esc(x.metric_unit)}` : "";
        const fUnit = x.factor_unit ? ` ${esc(x.factor_unit)}` : "";
        const exportLinks = rid
          ? `
            <a class="btn sm outline" href="/api/e26/export?id=${encodeURIComponent(rid)}&format=json">Export JSON</a>
            <a class="btn sm outline" href="/api/e26/export?id=${encodeURIComponent(rid)}&format=csv">Export CSV</a>
            <a class="btn sm primary" href="/api/e26/export?id=${encodeURIComponent(rid)}&format=md">Export E26 Note (.md)</a>`
          : "";

        return `
          <div class="e26-report" data-e26-idx="${idx}">
            <div class="card-head" style="margin-bottom:0">
              <div>
                <strong style="font-size:16px">E26 · ${esc(x.base_test)} · factor = <span class="mono">${esc(x.factor)}</span> (${esc(ca.factor_value)}${fUnit} vs ${esc(cb.factor_value)}${fUnit})</strong>
                <div class="mono muted">Trace: ${esc(x.trace_ref)} · ${esc(x.timestamp)}</div>
              </div>
              <div class="btn-row">
                ${exportLinks}
                <button type="button" class="btn sm secondary" data-copy-e26="${idx}">Copy JSON</button>
              </div>
            </div>

            <div class="visual-kpi-row">
              <div class="v-kpi"><span>Condition A (${esc(x.factor)}=${esc(ca.factor_value)})</span><strong>${esc(ca.measured)}${mUnit}</strong></div>
              <div class="v-kpi"><span>Condition B (${esc(x.factor)}=${esc(cb.factor_value)})</span><strong>${esc(cb.measured)}${mUnit}</strong></div>
              <div class="v-kpi"><span>Delta (B &minus; A)</span><strong>${Number(x.delta) >= 0 ? "+" : ""}${esc(x.delta)}${mUnit}</strong></div>
              <div class="v-kpi"><span>Relative Change</span><strong>${Number(x.pct_change || 0) >= 0 ? "+" : ""}${esc(x.pct_change ?? 0)}%</strong></div>
            </div>

            <div class="e26-summary-box">
              <p><strong>Controlled conditions:</strong> ${esc(x.controlled_conditions || "-")}</p>
              <p><strong>Condition A summary:</strong> ${esc(ca.narrative || ca.observed)}</p>
              <p><strong>Condition B summary:</strong> ${esc(cb.narrative || cb.observed)}</p>
              <div class="e26-highlight">Summary &amp; efficiency finding: ${esc(x.comparison_summary || "")}</div>
              <p><strong>Interpretation:</strong> ${esc(x.interpretation || "")}</p>
              <p><strong>Limitation:</strong> ${esc(x.limitation || "")}</p>
            </div>

            ${renderE26ComparisonChart(x)}

            <div class="table-compare-grid">
              <div>
                <h3>Condition A Summary (${esc(x.factor)}=${esc(ca.factor_value)}${fUnit})</h3>
                ${buildAutoTable(ca.summary_rows || [])}
              </div>
              <div>
                <h3>Condition B Summary (${esc(x.factor)}=${esc(cb.factor_value)}${fUnit})</h3>
                ${buildAutoTable(cb.summary_rows || [])}
              </div>
            </div>

            <details class="e26-details" open>
              <summary>Raw Trial Results (Condition A: ${(ca.raw_runs || []).length} rows · Condition B: ${(cb.raw_runs || []).length} rows)</summary>
              <div class="table-compare-grid" style="margin-top:8px">
                <div>
                  <h4 style="margin:4px 0 6px;font-size:12px">Condition A Raw Runs</h4>
                  ${buildAutoTable(ca.raw_runs || [])}
                </div>
                <div>
                  <h4 style="margin:4px 0 6px;font-size:12px">Condition B Raw Runs</h4>
                  ${buildAutoTable(cb.raw_runs || [])}
                </div>
              </div>
            </details>

            <details class="e26-details">
              <summary>Raw E26 Trace JSON</summary>
              <pre class="json-pre compact" id="e26-json-${idx}">${esc(JSON.stringify(x, null, 2))}</pre>
            </details>
          </div>`;
      })
      .join("");

    el.querySelectorAll("[data-copy-e26]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pre = $("e26-json-" + btn.dataset.copyE26);
        if (pre) copyText(pre.textContent, "E26 JSON");
      });
    });
  }

  // ---------------- Boot ----------------
  loadPresets();
  refreshState();
  refreshTests();
  connectSSE();
  stateTimer = setInterval(refreshState, 900);
  testTimer = setInterval(refreshTests, 1200);
})();
