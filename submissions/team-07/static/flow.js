// flow.js — animated visualisations for a layman audience.
// Three canvases: (1) job pipeline, (2) per-type "what happens", (3) FCFS vs Priority.
// All animation is client-side and self-contained (no external libraries).

const FLOW_COLORS = {
  queued: "#d29922", running: "#58a6ff", done: "#3fb950",
  rejected: "#f85149", idle: "#8b949e",
};
const TYPE_COLORS = {
  WAIT: "#d29922", CPU: "#58a6ff", FILE: "#3fb950", CHILD: "#bc8cff",
  RESOURCE: "#f778ba", MEMORY: "#79c0ff", LOCK: "#ffa657",
};
const TYPE_BLURB = {
  WAIT: "WAIT — a timed wait. The worker sleeps for N milliseconds, then the job completes. No shared data is touched.",
  CPU: "CPU — the job increments a shared counter N times. A lock makes each increment atomic so no updates are lost.",
  FILE: "FILE — the job appends one JSON line to a shared file. A lock guarantees clean, non-mixed lines.",
  CHILD: "CHILD — the service launches a helper program over a pipe, sends numbers, and reads back the reply. The child PID and exit status are recorded.",
  RESOURCE: "RESOURCE — the job acquires a number of logical units from a budget. If the budget is full it waits; if it asks for more than the total it is rejected as impossible.",
  MEMORY: "MEMORY — like RESOURCE but for a simulated memory budget in MiB. The job holds MiB while running and releases them when done.",
  LOCK: "LOCK — the job acquires two resource locks (A and B). A common global order prevents deadlock; a timeout can break circular wait.",
};

function lerp(a, b, t) { return a + (b - a) * t; }
function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}
function drawArrow(ctx, x1, y1, x2, y2, color) {
  ctx.strokeStyle = color || "#30363d";
  ctx.lineWidth = 2;
  ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
  const ang = Math.atan2(y2 - y1, x2 - x1);
  ctx.beginPath();
  ctx.moveTo(x2, y2);
  ctx.lineTo(x2 - 8 * Math.cos(ang - 0.4), y2 - 8 * Math.sin(ang - 0.4));
  ctx.lineTo(x2 - 8 * Math.cos(ang + 0.4), y2 - 8 * Math.sin(ang + 0.4));
  ctx.closePath(); ctx.fillStyle = color || "#30363d"; ctx.fill();
}

// =============================================================== PIPELINE
const pipeline = {
  canvas: null, ctx: null,
  running: false, speed: 1,
  workerCount: 2, capacity: 4, policy: "FCFS",
  tokens: [], workers: [], queue: [], results: [],
  rejectedCount: 0, spawnAccum: 0, nextId: 1, arrival: 0, lastT: 0,
  spawnInterval: 0.9,
};

function pipelineInit() {
  pipeline.canvas = document.getElementById("flowCanvas");
  pipeline.ctx = pipeline.canvas.getContext("2d");
  pipelineReset();
}

function pipelineReset() {
  pipeline.tokens = []; pipeline.queue = []; pipeline.results = [];
  pipeline.rejectedCount = 0; pipeline.spawnAccum = 0;
  pipeline.nextId = 1; pipeline.arrival = 0;
  pipeline.workers = [];
  for (let i = 0; i < pipeline.workerCount; i++) {
    pipeline.workers.push({ id: "W" + (i + 1), token: null, progress: 0, duration: 0, wakeFlash: 0 });
  }
}

function pipelineSpawn() {
  const type = document.getElementById("flowType").value;
  const priority = Math.floor(Math.random() * 4); // 0..3
  const token = {
    id: "J" + String(pipeline.nextId++).padStart(3, "0"),
    type, priority, arrival: pipeline.arrival++,
    x: 70, y: 190, tx: 70, ty: 190,
    stage: "submit", progress: 0, duration: 1.4 + Math.random() * 0.6,
    alpha: 1, rejected: false,
  };
  pipeline.tokens.push(token);
  // try to queue immediately
  if (pipeline.queue.length >= pipeline.capacity) {
    token.stage = "rejected"; token.rejected = true;
    token.tx = token.x; token.ty = 350;
    pipeline.rejectedCount++;
  } else {
    token.stage = "queue";
    pipeline.queue.push(token);
    layoutQueue();
  }
}

function layoutQueue() {
  pipeline.queue.forEach((t, i) => {
    t.tx = 175 + i * 62; t.ty = 190;
  });
}

function selectNext() {
  if (pipeline.queue.length === 0) return null;
  if (pipeline.policy === "PRIORITY") {
    let best = 0;
    for (let i = 1; i < pipeline.queue.length; i++) {
      const a = pipeline.queue[i], b = pipeline.queue[best];
      if (a.priority < b.priority || (a.priority === b.priority && a.arrival < b.arrival)) best = i;
    }
    return pipeline.queue.splice(best, 1)[0];
  }
  return pipeline.queue.shift();
}

function pipelineStep(dt) {
  // spawn
  pipeline.spawnAccum += dt;
  while (pipeline.spawnAccum >= pipeline.spawnInterval) {
    pipeline.spawnAccum -= pipeline.spawnInterval;
    pipelineSpawn();
  }
  // dispatch
  for (const w of pipeline.workers) {
    if (!w.token && pipeline.queue.length > 0) {
      const token = selectNext();
      if (token) {
        w.token = token; w.progress = 0; w.duration = token.duration;
        token.stage = "running"; w.wakeFlash = 1;
        layoutQueue();
      }
    }
  }
  // progress
  for (const w of pipeline.workers) {
    if (w.token) {
      w.progress += dt / w.duration;
      if (w.progress >= 1) {
        w.token.stage = "done";
        w.token.tx = 850; w.token.ty = 190;
        pipeline.results.push(w.token);
        w.token = null; w.progress = 0;
      }
    }
    if (w.wakeFlash > 0) w.wakeFlash = Math.max(0, w.wakeFlash - dt * 2);
  }
  // animate tokens toward targets
  for (const t of pipeline.tokens) {
    if (t.stage === "queue") { /* target set by layoutQueue */ }
    else if (t.stage === "running") {
      const w = pipeline.workers.find((w) => w.token === t);
      if (w) { const idx = pipeline.workers.indexOf(w); t.tx = 600; t.ty = 55 + idx * 62; }
    }
    t.x = lerp(t.x, t.tx, Math.min(1, dt * 6));
    t.y = lerp(t.y, t.ty, Math.min(1, dt * 6));
    if (t.rejected) t.alpha = Math.max(0, t.alpha - dt * 0.8);
  }
  // prune faded rejected tokens
  pipeline.tokens = pipeline.tokens.filter((t) => !(t.rejected && t.alpha <= 0.02));
  // keep results bounded
  if (pipeline.results.length > 12) pipeline.results.shift();
}

function pipelineRender() {
  const ctx = pipeline.ctx;
  ctx.clearRect(0, 0, pipeline.canvas.width, pipeline.canvas.height);
  ctx.fillStyle = "#0d1117";
  ctx.fillRect(0, 0, pipeline.canvas.width, pipeline.canvas.height);

  // stage boxes
  drawStageBox(ctx, 20, 150, 110, 80, "Submit", "#58a6ff");
  drawStageBox(ctx, 150, 150, 320, 80, "Queue (bounded)", "#d29922");
  drawStageBox(ctx, 540, 30, 200, 80 + pipeline.workerCount * 62, "Worker pool", "#3fb950");
  drawStageBox(ctx, 790, 150, 110, 80, "Result", "#3fb950");

  // arrows
  drawArrow(ctx, 132, 190, 148, 190);
  drawArrow(ctx, 472, 190, 538, 150);
  drawArrow(ctx, 742, 150 + pipeline.workerCount * 31, 788, 190);

  // queue slots
  for (let i = 0; i < pipeline.capacity; i++) {
    const x = 165 + i * 62;
    ctx.strokeStyle = i < pipeline.queue.length ? "#d29922" : "#30363d";
    ctx.setLineDash(i < pipeline.queue.length ? [] : [4, 4]);
    roundRect(ctx, x, 170, 52, 40, 6); ctx.stroke();
    ctx.setLineDash([]);
  }

  // workers
  pipeline.workers.forEach((w, i) => {
    const x = 560, y = 55 + i * 62;
    const busy = !!w.token;
    ctx.fillStyle = busy ? "rgba(88,166,255,0.12)" : "rgba(139,148,158,0.08)";
    roundRect(ctx, x, y, 160, 48, 8); ctx.fill();
    ctx.strokeStyle = busy ? "#58a6ff" : "#30363d"; ctx.stroke();
    ctx.fillStyle = busy ? "#58a6ff" : "#8b949e";
    ctx.font = "12px Segoe UI";
    ctx.fillText(w.id + (busy ? "  running " + w.token.id : "  idle (blocked)"), x + 10, y + 20);
    if (busy) {
      ctx.fillStyle = "#21262d";
      roundRect(ctx, x + 10, y + 30, 140, 8, 4); ctx.fill();
      ctx.fillStyle = "#58a6ff";
      roundRect(ctx, x + 10, y + 30, 140 * Math.min(1, w.progress), 8, 4); ctx.fill();
    }
    if (w.wakeFlash > 0) {
      ctx.strokeStyle = `rgba(63,185,80,${w.wakeFlash})`;
      roundRect(ctx, x - 3, y - 3, 166, 54, 10); ctx.stroke();
    }
  });

  // tokens
  for (const t of pipeline.tokens) {
    ctx.globalAlpha = t.alpha;
    const color = t.rejected ? FLOW_COLORS.rejected
      : t.stage === "done" ? FLOW_COLORS.done
      : t.stage === "running" ? FLOW_COLORS.running
      : FLOW_COLORS.queued;
    ctx.fillStyle = color;
    roundRect(ctx, t.x - 24, t.y - 16, 48, 32, 6); ctx.fill();
    ctx.fillStyle = "#0d1117";
    ctx.font = "bold 11px Segoe UI";
    ctx.textAlign = "center";
    ctx.fillText(t.id, t.x, t.y - 2);
    ctx.font = "9px Segoe UI";
    ctx.fillText(t.type + " p" + t.priority, t.x, t.y + 10);
    ctx.textAlign = "left";
    ctx.globalAlpha = 1;
  }

  pipelineNarration();
}

function drawStageBox(ctx, x, y, w, h, label, color) {
  ctx.strokeStyle = color; ctx.fillStyle = "rgba(22,27,34,0.6)";
  roundRect(ctx, x, y, w, h, 10); ctx.fill(); ctx.stroke();
  ctx.fillStyle = color; ctx.font = "bold 13px Segoe UI";
  ctx.fillText(label, x + 10, y + 20);
}

function pipelineNarration() {
  const busy = pipeline.workers.filter((w) => w.token);
  const idle = pipeline.workers.length - busy.length;
  const parts = [];
  parts.push(`Queue: ${pipeline.queue.length}/${pipeline.capacity} waiting.`);
  if (busy.length) {
    parts.push(busy.map((w) => `${w.id} running ${w.token.id} (${w.token.type}, p${w.token.priority})`).join("; ") + ".");
  }
  if (idle) parts.push(`${idle} worker${idle > 1 ? "s" : ""} idle — blocked on the condition variable (no polling).`);
  if (pipeline.rejectedCount) parts.push(`${pipeline.rejectedCount} rejected (queue full).`);
  parts.push(`Completed: ${pipeline.results.length}.`);
  document.getElementById("flowNarration").textContent = parts.join("  ");
}

// =============================================================== TYPE INSET
let typePhase = 0;
function typeRender() {
  const canvas = document.getElementById("typeCanvas");
  const ctx = canvas.getContext("2d");
  const type = document.getElementById("flowType").value;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = "#0d1117"; ctx.fillRect(0, 0, canvas.width, canvas.height);
  typePhase += 0.02;
  const cx = canvas.width / 2;

  ctx.font = "13px Segoe UI"; ctx.fillStyle = "#e6edf3";
  ctx.textAlign = "center";
  ctx.fillText(type + " job — what happens inside the worker", cx, 22);
  ctx.textAlign = "left";

  if (type === "WAIT") {
    const p = (Math.sin(typePhase) + 1) / 2;
    drawBar(ctx, cx - 150, 70, 300, 24, p, TYPE_COLORS.WAIT, `sleeping ${(p * 250).toFixed(0)} ms / 250 ms`);
  } else if (type === "CPU") {
    const n = Math.floor(typePhase * 50) % 10000;
    ctx.fillStyle = TYPE_COLORS.CPU;
    ctx.font = "bold 28px monospace"; ctx.textAlign = "center";
    ctx.fillText("counter = " + n, cx, 80);
    ctx.font = "12px Segoe UI"; ctx.fillStyle = "#8b949e";
    ctx.fillText("each +1 is wrapped in a lock (atomic)", cx, 105);
    ctx.textAlign = "left";
  } else if (type === "FILE") {
    const lines = Math.floor(typePhase * 2) % 6;
    ctx.strokeStyle = "#30363d"; roundRect(ctx, cx - 120, 45, 240, 80, 8); ctx.stroke();
    ctx.fillStyle = "#8b949e"; ctx.font = "11px monospace";
    for (let i = 0; i < lines; i++) {
      ctx.fillText(`{"id":"J${i}", "text":"OK"}`, cx - 110, 62 + i * 13);
    }
    ctx.fillStyle = TYPE_COLORS.FILE; ctx.font = "12px Segoe UI";
    ctx.fillText("one JSON line per job, lock-protected", cx - 110, 140);
  } else if (type === "CHILD") {
    ctx.fillStyle = "#bc8cff"; roundRect(ctx, cx - 160, 60, 90, 40, 8); ctx.fill();
    ctx.fillStyle = "#0d1117"; ctx.font = "12px Segoe UI";
    ctx.fillText("parent", cx - 145, 84);
    ctx.fillStyle = "#bc8cff"; roundRect(ctx, cx + 70, 60, 90, 40, 8); ctx.fill();
    ctx.fillStyle = "#0d1117"; ctx.fillText("child (helper)", cx + 76, 84);
    const p = (Math.sin(typePhase) + 1) / 2;
    const x1 = cx - 70 + p * 140;
    drawArrow(ctx, cx - 68, 80, x1, 80, "#bc8cff");
    ctx.fillStyle = "#8b949e"; ctx.font = "11px monospace";
    ctx.fillText("pipe: \"ADD 7 5\"  ->  reply 12, exit 0", cx - 110, 125);
  } else if (type === "RESOURCE" || type === "MEMORY") {
    const used = (Math.sin(typePhase) + 1) / 2 * (type === "RESOURCE" ? 4 : 8);
    const total = type === "RESOURCE" ? 4 : 8;
    drawBar(ctx, cx - 150, 70, 300, 24, used / total, TYPE_COLORS[type],
            `holding ${used.toFixed(1)} / ${total} ${type === "RESOURCE" ? "units" : "MiB"}`);
  } else if (type === "LOCK") {
    const p = (Math.sin(typePhase) + 1) / 2;
    drawLock(ctx, cx - 80, 70, p > 0.5, "#ffa657", "A");
    drawLock(ctx, cx + 40, 70, p > 0.2, "#ffa657", "B");
    ctx.fillStyle = "#8b949e"; ctx.font = "11px Segoe UI";
    ctx.fillText("common order A then B prevents deadlock", cx - 110, 130);
  }
  document.getElementById("typeExplanation").textContent = TYPE_BLURB[type];
}

function drawBar(ctx, x, y, w, h, frac, color, label) {
  ctx.fillStyle = "#21262d"; roundRect(ctx, x, y, w, h, 6); ctx.fill();
  ctx.fillStyle = color; roundRect(ctx, x, y, w * Math.max(0, Math.min(1, frac)), h, 6); ctx.fill();
  ctx.fillStyle = "#e6edf3"; ctx.font = "12px Segoe UI"; ctx.textAlign = "center";
  ctx.fillText(label, x + w / 2, y + h / 2 + 4); ctx.textAlign = "left";
}

function drawLock(ctx, x, y, open, color, label) {
  ctx.strokeStyle = color; ctx.lineWidth = 3;
  ctx.beginPath();
  const sh = open ? -8 : 0;
  ctx.arc(x + 12, y + sh, 10, Math.PI, 0);
  ctx.stroke();
  ctx.fillStyle = color; roundRect(ctx, x, y + 8, 24, 20, 4); ctx.fill();
  ctx.fillStyle = "#0d1117"; ctx.font = "bold 12px Segoe UI"; ctx.textAlign = "center";
  ctx.fillText(label, x + 12, y + 22); ctx.textAlign = "left";
}

// =============================================================== SCHEDULING
// Same 4 jobs (fixed priorities, fixed arrival order) dispatched under FCFS vs Priority.
const SCHED_JOBS = [
  { id: "J001", priority: 3 },
  { id: "J002", priority: 1 },
  { id: "J003", priority: 2 },
  { id: "J004", priority: 1 },
];
function fcfsOrder() { return SCHED_JOBS.map((j) => j.id); }
function priorityOrder() {
  return [...SCHED_JOBS].sort((a, b) => a.priority - b.priority || 0).map((j) => j.id);
}
let schedPhase = 0;
function schedRender() {
  const canvas = document.getElementById("schedCanvas");
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = "#0d1117"; ctx.fillRect(0, 0, canvas.width, canvas.height);
  schedPhase += 0.01;
  const showCount = Math.floor((schedPhase % 4)) + 1; // reveal dispatch order progressively

  ctx.font = "bold 13px Segoe UI";
  ctx.fillStyle = "#d29922"; ctx.fillText("FCFS  (arrival order)", 30, 30);
  ctx.fillStyle = "#58a6ff"; ctx.fillText("Priority  (lowest number first, ties by arrival)", 30, 100);

  const fo = fcfsOrder(), po = priorityOrder();
  drawOrderRow(ctx, 30, 45, fo, showCount, "#d29922");
  drawOrderRow(ctx, 30, 115, po, showCount, "#58a6ff");

  ctx.fillStyle = "#8b949e"; ctx.font = "11px Segoe UI";
  ctx.fillText("Jobs arriving in order: J001(p3), J002(p1), J003(p2), J004(p1). " +
               "FCFS ignores priority; Priority reorders to J002, J004, J003, J001.", 30, 160);
}
function drawOrderRow(ctx, x, y, order, showCount, color) {
  for (let i = 0; i < showCount && i < order.length; i++) {
    const job = SCHED_JOBS.find((j) => j.id === order[i]);
    const bx = x + i * 150;
    ctx.fillStyle = color; roundRect(ctx, bx, y, 130, 40, 8); ctx.fill();
    ctx.fillStyle = "#0d1117"; ctx.font = "bold 12px Segoe UI";
    ctx.fillText(`${i + 1}. ${job.id} (p${job.priority})`, bx + 10, y + 24);
  }
  for (let i = showCount; i < order.length; i++) {
    const bx = x + i * 150;
    ctx.strokeStyle = "#30363d"; ctx.setLineDash([4, 4]);
    roundRect(ctx, bx, y, 130, 40, 8); ctx.stroke(); ctx.setLineDash([]);
  }
}

// =============================================================== EXPERIMENTS
const experiment = { selected: null, phase: 0 };

const T21_DATA = [
  { workers: 1, throughput: 3.96, elapsed: 3.03 },
  { workers: 2, throughput: 7.92, elapsed: 1.52 },
  { workers: 4, throughput: 15.42, elapsed: 0.78 },
  { workers: 8, throughput: 17.0, elapsed: 0.70 },
];

function expRender() {
  const canvas = document.getElementById("expCanvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const w = canvas.width, h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = "#0d1117"; ctx.fillRect(0, 0, w, h);
  experiment.phase += 1;
  if (!experiment.selected) {
    ctx.fillStyle = "#8b949e"; ctx.font = "13px Segoe UI"; ctx.textAlign = "center";
    ctx.fillText("Select an experiment (T21-T24) to see it animated.", w / 2, h / 2);
    ctx.textAlign = "left";
    return;
  }
  if (experiment.selected === "T21") expT21(ctx, w, h);
  else if (experiment.selected === "T22") expT22(ctx, w, h);
  else if (experiment.selected === "T23") expT23(ctx, w, h);
  else if (experiment.selected === "T24") expT24(ctx, w, h);
}

function setExperiment(tid) {
  experiment.selected = tid;
  experiment.phase = 0;
  document.querySelectorAll("[data-exp]").forEach((b) =>
    b.style.borderColor = b.dataset.exp === tid ? "#58a6ff" : "#30363d");
}

function expT21(ctx, w, h) {
  const grow = Math.min(1, experiment.phase / 60);
  const maxT = 18, barW = 90, gap = 70, x0 = 130, baseY = h - 55;
  ctx.fillStyle = "#e6edf3"; ctx.font = "bold 13px Segoe UI";
  ctx.fillText("T21 Scaling — median throughput (jobs/s) vs worker count", 20, 24);
  ctx.strokeStyle = "#30363d"; ctx.beginPath(); ctx.moveTo(x0 - 20, baseY); ctx.lineTo(w - 30, baseY); ctx.stroke();
  T21_DATA.forEach((d, i) => {
    const x = x0 + i * (barW + gap);
    const bh = (d.throughput / maxT) * (baseY - 55) * grow;
    ctx.fillStyle = i === 3 ? "#f85149" : "#58a6ff";
    roundRect(ctx, x, baseY - bh, barW, bh, 4); ctx.fill();
    ctx.fillStyle = "#e6edf3"; ctx.font = "12px Segoe UI"; ctx.textAlign = "center";
    ctx.fillText(d.workers + " workers", x + barW / 2, baseY + 18);
    ctx.fillText(d.throughput.toFixed(1) + " j/s", x + barW / 2, baseY - bh - 6);
    ctx.textAlign = "left";
  });
  document.getElementById("expNarration").textContent =
    "Throughput rises ~linearly to 4 workers (3.96 -> 15.4 jobs/s), then FLATTENS at 8 (17.0). " +
    "Wait-bound jobs already overlap at 4 workers; extra workers add scheduling overhead. 8 workers != 8x speedup.";
}

function expT22(ctx, w, h) {
  const grow = Math.min(1, experiment.phase / 60);
  // elapsed seconds for 1 vs 4 workers; CPU-bound ~flat, I/O-bound drops
  const rows = [
    { label: "CPU-bound (10k locked increments)", w1: 0.14, w4: 0.14, color: "#58a6ff" },
    { label: "I/O-bound (file write/sync/read)", w1: 0.50, w4: 0.15, color: "#3fb950" },
  ];
  ctx.fillStyle = "#e6edf3"; ctx.font = "bold 13px Segoe UI";
  ctx.fillText("T22 CPU vs File I/O — elapsed time (s), 1 vs 4 workers", 20, 24);
  const maxE = 0.6, barH = 22, x0 = 320;
  rows.forEach((r, ri) => {
    const y0 = 60 + ri * 80;
    ctx.fillStyle = r.color; ctx.font = "12px Segoe UI";
    ctx.fillText(r.label, 20, y0 + 14);
    [["1 worker", r.w1], ["4 workers", r.w4]].forEach(([lab, val], ci) => {
      const y = y0 + ci * 30;
      const bw = (val / maxE) * (w - x0 - 60) * grow;
      ctx.fillStyle = "#21262d"; roundRect(ctx, x0, y, w - x0 - 60, barH, 4); ctx.fill();
      ctx.fillStyle = r.color; roundRect(ctx, x0, y, bw, barH, 4); ctx.fill();
      ctx.fillStyle = "#e6edf3"; ctx.font = "11px Segoe UI";
      ctx.fillText(lab + ": " + val.toFixed(2) + "s", x0 + 8, y + 15);
    });
  });
  document.getElementById("expNarration").textContent =
    "CPU-bound jobs are lock- and GIL-bound: 4 workers do NOT speed them up (0.14s -> 0.14s). " +
    "File I/O jobs overlap on waits: 4 workers nearly cut elapsed time (0.50s -> 0.15s). " +
    "This is the difference between CPU-bound and I/O-bound concurrency.";
}

function expT23(ctx, w, h) {
  // timeline of budget usage over an 8 MiB budget
  const total = 8;
  // keyframes: [phase, used, note]
  const keys = [
    [0, 0, "idle"], [30, 6, "hold 6 MiB job (running)"], [70, 6, "4 MiB job WAITS (6+4>8)"],
    [100, 6, "9 MiB request REJECTED (>8)"], [130, 0, "release 6 MiB job"],
    [160, 4, "4 MiB job RUNS"], [190, 0, "4 MiB completes — usage 0"],
  ];
  const cycle = 220;
  const p = experiment.phase % cycle;
  let used = 0, note = "";
  for (let i = 0; i < keys.length; i++) {
    if (p >= keys[i][0]) { used = keys[i][1]; note = keys[i][2]; }
  }
  ctx.fillStyle = "#e6edf3"; ctx.font = "bold 13px Segoe UI";
  ctx.fillText("T23 Memory Budget — 8 MiB simulated budget", 20, 24);
  const barX = 60, barY = 90, barW = w - 120, barH = 40;
  ctx.fillStyle = "#21262d"; roundRect(ctx, barX, barY, barW, barH, 8); ctx.fill();
  ctx.fillStyle = used > total ? "#f85149" : "#79c0ff";
  roundRect(ctx, barX, barY, barW * (used / total), barH, 8); ctx.fill();
  ctx.fillStyle = "#e6edf3"; ctx.font = "bold 14px Segoe UI"; ctx.textAlign = "center";
  ctx.fillText(used + " / " + total + " MiB used", barX + barW / 2, barY + 26);
  ctx.textAlign = "left";
  ctx.fillStyle = "#d29922"; ctx.font = "13px Segoe UI";
  ctx.fillText(note, 60, barY + 70);
  // markers
  ctx.fillStyle = "#8b949e"; ctx.font = "11px Segoe UI";
  ctx.fillText("4 MiB job waits while 6 MiB is held; 9 MiB is impossible; release lets 4 MiB run; usage returns to 0.", 60, barY + 95);
  document.getElementById("expNarration").textContent =
    "Budget is 8 MiB. Holding 6 MiB means a 4 MiB job must WAIT (6+4>8). A 9 MiB request is REJECTED " +
    "as impossible (>8). Releasing the 6 MiB job frees the budget so the 4 MiB job RUNS, then usage returns to 0.";
}

function expT24(ctx, w, h) {
  const pattern = [false, true, false, false, true, false]; // S,E,S,S,E,S
  const perJob = 40; // frames per job
  const p = experiment.phase % (pattern.length * perJob + 40);
  const idx = Math.min(pattern.length - 1, Math.floor(p / perJob));
  const sub = (p % perJob) / perJob;
  ctx.fillStyle = "#e6edf3"; ctx.font = "bold 13px Segoe UI";
  ctx.fillText("T24 Fault Injection — children: success / error / success x2 (4x sum 12, 2x exit 2)", 20, 24);
  let sums = 0, fails = 0;
  for (let i = 0; i <= idx; i++) {
    const done = i < idx || (i === idx && sub > 0.7);
    const forceFail = pattern[i];
    const x = 40 + i * 145, y = 70;
    // child box
    ctx.fillStyle = done ? (forceFail ? "#f85149" : "#3fb950") : "#21262d";
    roundRect(ctx, x, y, 120, 70, 8); ctx.fill();
    ctx.strokeStyle = forceFail ? "#f85149" : "#3fb950"; ctx.stroke();
    ctx.fillStyle = "#e6edf3"; ctx.font = "12px Segoe UI";
    ctx.fillText(forceFail ? "FAIL" : "ADD 7 5", x + 12, y + 24);
    if (done) {
      ctx.fillText(forceFail ? "exit 2" : "reply 12, exit 0", x + 12, y + 48);
      if (forceFail) fails++; else sums++;
    } else {
      ctx.fillStyle = "#8b949e"; ctx.fillText("running...", x + 12, y + 48);
    }
  }
  ctx.fillStyle = "#d29922"; ctx.font = "bold 13px Segoe UI";
  ctx.fillText("sums of 12: " + sums + "    exits with code 2: " + fails + "    resource usage: 0", 40, 180);
  document.getElementById("expNarration").textContent =
    "Pattern [success, error, success] run twice -> 4 successful sums of 12 and 2 child exits with code 2. " +
    "Only the failed jobs error; the service keeps running and resource usage returns to zero.";
}

// =============================================================== MAIN LOOP
let lastFrame = 0;
function frame(now) {
  const dt = Math.min(0.05, (now - lastFrame) / 1000) * pipeline.speed;
  lastFrame = now;
  if (pipeline.running) pipelineStep(dt);
  pipelineRender();
  typeRender();
  schedRender();
  expRender();
  requestAnimationFrame(frame);
}

// =============================================================== WIRING
function wireFlow() {
  pipelineInit();
  pipeline.workerCount = Number(document.getElementById("flowWorkers").value);
  pipeline.capacity = Number(document.getElementById("flowCapacity").value);
  pipelineReset();

  document.getElementById("flowPlay").addEventListener("click", () => {
    pipeline.running = !pipeline.running;
    document.getElementById("flowPlay").textContent = pipeline.running ? "Pause" : "Play";
  });
  document.getElementById("flowStep").addEventListener("click", () => {
    pipelineStep(0.4); pipelineRender();
  });
  document.getElementById("flowReset").addEventListener("click", () => {
    pipeline.running = false;
    document.getElementById("flowPlay").textContent = "Play";
    pipeline.workerCount = Number(document.getElementById("flowWorkers").value);
    pipeline.capacity = Number(document.getElementById("flowCapacity").value);
    pipelineReset();
  });
  document.getElementById("flowWorkers").addEventListener("change", (e) => {
    pipeline.workerCount = Number(e.target.value); pipelineReset();
  });
  document.getElementById("flowCapacity").addEventListener("change", (e) => {
    pipeline.capacity = Number(e.target.value); layoutQueue();
  });
  document.getElementById("flowPolicy").addEventListener("change", (e) => {
    pipeline.policy = e.target.value;
  });
  document.getElementById("flowSpeed").addEventListener("input", (e) => {
    pipeline.speed = Number(e.target.value);
  });
  // experiment buttons
  document.querySelectorAll("[data-exp]").forEach((b) => {
    b.addEventListener("click", () => setExperiment(b.dataset.exp));
  });
  document.getElementById("expClear").addEventListener("click", () => setExperiment(null));
  lastFrame = performance.now();
  requestAnimationFrame(frame);
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", wireFlow);
} else {
  wireFlow();
}