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

// Theme-aware canvas colours. Read live so the canvases follow the theme toggle.
function canvasTheme() {
  const light = document.documentElement.dataset.theme === "light";
  return light
    ? { bg: "#f6f8fa", text: "#1f2328", sub: "#57606a", stage: "rgba(9,105,218,0.07)" }
    : { bg: "#0d1117", text: "#e6edf3", sub: "#8b949e", stage: "rgba(22,27,34,0.6)" };
}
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
  ctx.fillStyle = canvasTheme().bg;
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
  ctx.strokeStyle = color; ctx.fillStyle = canvasTheme().stage;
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
  ctx.fillStyle = canvasTheme().bg; ctx.fillRect(0, 0, canvas.width, canvas.height);
  typePhase += 0.02;
  const cx = canvas.width / 2;

  ctx.font = "13px Segoe UI"; ctx.fillStyle = canvasTheme().text;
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
  ctx.fillStyle = canvasTheme().text; ctx.font = "12px Segoe UI"; ctx.textAlign = "center";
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
  ctx.fillStyle = canvasTheme().bg; ctx.fillRect(0, 0, canvas.width, canvas.height);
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
  ctx.fillStyle = canvasTheme().bg; ctx.fillRect(0, 0, w, h);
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
  ctx.fillStyle = canvasTheme().text; ctx.font = "bold 13px Segoe UI";
  ctx.fillText("T21 Scaling — median throughput (jobs/s) vs worker count", 20, 24);
  ctx.strokeStyle = "#30363d"; ctx.beginPath(); ctx.moveTo(x0 - 20, baseY); ctx.lineTo(w - 30, baseY); ctx.stroke();
  T21_DATA.forEach((d, i) => {
    const x = x0 + i * (barW + gap);
    const bh = (d.throughput / maxT) * (baseY - 55) * grow;
    ctx.fillStyle = i === 3 ? "#f85149" : "#58a6ff";
    roundRect(ctx, x, baseY - bh, barW, bh, 4); ctx.fill();
    ctx.fillStyle = canvasTheme().text; ctx.font = "12px Segoe UI"; ctx.textAlign = "center";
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
  ctx.fillStyle = canvasTheme().text; ctx.font = "bold 13px Segoe UI";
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
      ctx.fillStyle = canvasTheme().text; ctx.font = "11px Segoe UI";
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
  ctx.fillStyle = canvasTheme().text; ctx.font = "bold 13px Segoe UI";
  ctx.fillText("T23 Memory Budget — 8 MiB simulated budget", 20, 24);
  const barX = 60, barY = 90, barW = w - 120, barH = 40;
  ctx.fillStyle = "#21262d"; roundRect(ctx, barX, barY, barW, barH, 8); ctx.fill();
  ctx.fillStyle = used > total ? "#f85149" : "#79c0ff";
  roundRect(ctx, barX, barY, barW * (used / total), barH, 8); ctx.fill();
  ctx.fillStyle = canvasTheme().text; ctx.font = "bold 14px Segoe UI"; ctx.textAlign = "center";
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
  ctx.fillStyle = canvasTheme().text; ctx.font = "bold 13px Segoe UI";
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
    ctx.fillStyle = canvasTheme().text; ctx.font = "12px Segoe UI";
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

// =============================================================== TEST FLOWS (all 25)
// Every published test T01-T25 gets an animated scene so a layman can SEE how
// the test works. Pipeline tests use a small discrete-event simulator that
// mirrors the real engine (bounded queue, FCFS/priority, hold gate, drain).
const testFlow = { current: null, t: 0, sim: null, status: "" };

const TF_LABELS = {
  T01: "T01 Lifecycle", T02: "T02 Validation", T03: "T03 Unique IDs",
  T04: "T04 Sequential", T05: "T05 Parallel", T06: "T06 Bounded Queue",
  T07: "T07 Blocking", T08: "T08 Tags", T09: "T09 FCFS", T10: "T10 Priority",
  T11: "T11 Locked Counter", T12: "T12 File Lines", T13: "T13 Lock Order",
  T14: "T14 Child IPC", T15: "T15 Child Fault", T16: "T16 Resource Gate",
  T17: "T17 Benchmark", T18: "T18 Graceful Stop", T19: "T19 Lock Exactness",
  T20: "T20 Deadlock", T21: "T21 Scaling", T22: "T22 CPU vs I/O",
  T23: "T23 Memory Budget", T24: "T24 Fault Inject", T25: "T25 CPU vs RSS",
};

function tfHeader(ctx, w, title, sub) {
  ctx.fillStyle = canvasTheme().text; ctx.font = "bold 14px Segoe UI";
  ctx.fillText(title, 20, 24);
  if (sub) { ctx.fillStyle = "#8b949e"; ctx.font = "12px Segoe UI"; ctx.fillText(sub, 20, 42); }
}
function tfChip(ctx, x, y, label, color, cw, ch) {
  ctx.fillStyle = color; roundRect(ctx, x, y, cw, ch, 6); ctx.fill();
  ctx.fillStyle = "#0d1117"; ctx.font = "bold 11px Segoe UI"; ctx.textAlign = "center";
  ctx.fillText(label, x + cw / 2, y + ch / 2 + 4); ctx.textAlign = "left";
}
function tfStatus(s) { testFlow.status = s; }

// ---- discrete-event pipeline simulation (mirrors the engine) ----
function buildPipeline(cfg) {
  const dt = 0.01;
  const W = cfg.workers;
  const cur = new Array(W).fill(null);
  const queue = [];
  const results = [];
  const rejected = [];
  const events = [];
  let ai = 0, stopped = false;
  const horizon = cfg.horizon || 30;
  for (let t = 0; t <= horizon; t += dt) {
    while (ai < cfg.jobs.length) {
      const j = cfg.jobs[ai];
      const at = j.arriveAt !== undefined ? j.arriveAt : ai * (cfg.interval || 0.3);
      if (at > t + 1e-9) break;
      ai++;
      events.push({ t, kind: "SUBMITTED", jobId: j.id });
      if (j.invalid) {
        rejected.push({ id: j.id, at: t, reason: "INVALID_PARAMS" });
        events.push({ t, kind: "REJECTED", jobId: j.id, reason: "INVALID_PARAMS" });
        continue;
      }
      if (stopped) {
        rejected.push({ id: j.id, at: t, reason: "SHUTTING_DOWN" });
        events.push({ t, kind: "REJECTED", jobId: j.id, reason: "SHUTTING_DOWN" });
        continue;
      }
      if (queue.length >= cfg.capacity) {
        rejected.push({ id: j.id, at: t, reason: "QUEUE_FULL" });
        events.push({ t, kind: "REJECTED", jobId: j.id, reason: "QUEUE_FULL" });
      } else {
        queue.push({ id: j.id, type: j.type, prio: j.prio, dur: j.dur || 1.2, arrivedAt: t });
        events.push({ t, kind: "QUEUED", jobId: j.id });
      }
    }
    for (let w = 0; w < W; w++) {
      if (cur[w] || queue.length === 0) continue;
      let idx = 0;
      if (cfg.policy === "PRIORITY") {
        for (let i = 1; i < queue.length; i++) {
          const a = queue[i], b = queue[idx];
          if (a.prio < b.prio || (a.prio === b.prio && a.arrivedAt < b.arrivedAt)) idx = i;
        }
      }
      const item = queue.splice(idx, 1)[0];
      cur[w] = { id: item.id, type: item.type, startAt: t, dur: item.dur, held: false, worker: "W" + (w + 1) };
      const ev = { t, kind: "STARTED", jobId: item.id, worker: cur[w].worker, dur: item.dur };
      if (item.hold && cfg.holdUntil !== undefined) {
        cur[w].held = true; cur[w].holdUntil = cfg.holdUntil;
        ev.heldUntil = cfg.holdUntil;
      }
      events.push(ev);
    }
    for (let w = 0; w < W; w++) {
      const c = cur[w];
      if (c && c.held && t >= c.holdUntil) { c.held = false; c.startAt = t; }
    }
    for (let w = 0; w < W; w++) {
      const c = cur[w];
      if (c && !c.held && t >= c.startAt + c.dur) {
        results.push({ id: c.id, type: c.type, finishedAt: t, worker: c.worker });
        events.push({ t, kind: "COMPLETED", jobId: c.id, worker: c.worker });
        cur[w] = null;
      }
    }
    if (cfg.stopAt !== undefined && !stopped && t >= cfg.stopAt) {
      stopped = true;
      events.push({ t, kind: "SHUTDOWN_REQUEST" });
    }
  }
  return { events, results, rejected, horizon };
}

function renderPipelineScene(ctx, w, h, sim, cfg, t) {
  tfHeader(ctx, w, cfg.title, cfg.sub || "");
  const submitX = 15, submitY = 118, submitW = 88, submitH = 56;
  const qX = 140, qY = 118, slotW = 52, slotH = 42, slotGap = 58;
  const capVis = Math.min(cfg.capacity, 8);
  const wX = 555, wY0 = 48, wW = 190, wH = 42, wGap = 50;
  const resY = 252;

  drawStageBox(ctx, submitX, submitY, submitW, submitH, "Submit", "#58a6ff");
  drawStageBox(ctx, qX - 8, qY - 10, capVis * slotGap + 8, slotH + 20, "Queue (bounded " + cfg.capacity + ")", "#d29922");
  drawStageBox(ctx, wX - 8, wY0 - 10, wW + 16, cfg.workers * wGap + 12, "Worker pool (" + cfg.workers + ")", "#3fb950");
  drawArrow(ctx, submitX + submitW, submitY + submitH / 2, qX - 12, submitY + submitH / 2);
  drawArrow(ctx, qX + capVis * slotGap - 2, submitY + submitH / 2, wX - 12, wY0 + (cfg.workers * wGap) / 2);

  for (let i = 0; i < capVis; i++) {
    ctx.strokeStyle = "#30363d"; ctx.setLineDash([4, 4]);
    roundRect(ctx, qX + i * slotGap, qY, slotW, slotH, 6); ctx.stroke(); ctx.setLineDash([]);
  }
  for (let wi = 0; wi < cfg.workers; wi++) {
    const y = wY0 + wi * wGap;
    ctx.fillStyle = "rgba(139,148,158,0.08)"; roundRect(ctx, wX, y, wW, wH, 8); ctx.fill();
    ctx.strokeStyle = "#30363d"; ctx.stroke();
    ctx.fillStyle = "#8b949e"; ctx.font = "11px Segoe UI";
    ctx.fillText("W" + (wi + 1) + "  idle (blocked on condition)", wX + 8, y + 16);
  }

  const js = {};
  for (const e of sim.events) {
    if (!e.jobId) continue;
    const s = js[e.jobId] || (js[e.jobId] = {});
    if (e.kind === "SUBMITTED") s.submitted = e.t;
    else if (e.kind === "QUEUED") s.queued = e.t;
    else if (e.kind === "STARTED") { s.started = e.t; s.worker = e.worker; s.dur = e.dur; s.heldUntil = e.heldUntil; }
    else if (e.kind === "COMPLETED") s.completed = e.t;
    else if (e.kind === "REJECTED") { s.rejected = e.t; s.reason = e.reason; }
  }

  let qi = 0;
  for (const j of cfg.jobs) {
    const s = js[j.id];
    if (!s || s.queued === undefined || s.queued > t) continue;
    if ((s.started !== undefined && s.started <= t) || s.completed !== undefined || s.rejected !== undefined) continue;
    if (qi < capVis) {
      tfChip(ctx, qX + qi * slotGap + 2, qY + 2, j.id, FLOW_COLORS.queued, slotW - 4, slotH - 14);
      ctx.fillStyle = "#8b949e"; ctx.font = "9px Segoe UI"; ctx.textAlign = "center";
      ctx.fillText(j.type + " p" + (j.prio || 0), qX + qi * slotGap + slotW / 2, qY + slotH - 5);
      ctx.textAlign = "left";
    }
    qi++;
  }

  let running = 0;
  for (const j of cfg.jobs) {
    const s = js[j.id];
    if (!s || s.started === undefined || s.started > t) continue;
    if (s.completed !== undefined && s.completed <= t) continue;
    running++;
    const wi = parseInt(String(s.worker).slice(1), 10) - 1;
    const y = wY0 + wi * wGap;
    const held = s.heldUntil !== undefined && t < s.heldUntil;
    ctx.fillStyle = held ? "rgba(210,153,34,0.14)" : "rgba(88,166,255,0.12)";
    roundRect(ctx, wX, y, wW, wH, 8); ctx.fill();
    ctx.strokeStyle = held ? "#d29922" : "#58a6ff"; ctx.stroke();
    ctx.fillStyle = held ? "#d29922" : "#58a6ff"; ctx.font = "11px Segoe UI";
    ctx.fillText(s.worker + "  " + (held ? "holding " + j.id + " (gate)" : "running " + j.id + " (" + j.type + ")"), wX + 8, y + 16);
    const prog = held ? 0 : Math.min(1, (t - s.started) / (s.dur || 1));
    ctx.fillStyle = "#21262d"; roundRect(ctx, wX + 8, y + 26, wW - 16, 8, 4); ctx.fill();
    ctx.fillStyle = held ? "#d29922" : "#58a6ff";
    roundRect(ctx, wX + 8, y + 26, (wW - 16) * prog, 8, 4); ctx.fill();
    if (!held && t - s.started < 0.5) {
      ctx.strokeStyle = "rgba(63,185,80," + (1 - (t - s.started) / 0.5).toFixed(2) + ")";
      roundRect(ctx, wX - 3, y - 3, wW + 6, wH + 6, 10); ctx.stroke();
    }
  }

  const done = sim.results.filter((r) => r.finishedAt <= t);
  const rej = sim.rejected.filter((r) => r.at <= t);
  const all = done.map((r) => ({ id: r.id, at: r.finishedAt, kind: "done" }))
    .concat(rej.map((r) => ({ id: r.id, at: r.at, kind: "rej", reason: r.reason })))
    .sort((a, b) => a.at - b.at);
  const show = all.slice(-10);
  ctx.fillStyle = "#8b949e"; ctx.font = "11px Segoe UI";
  ctx.fillText("Results:", 15, resY - 6);
  show.forEach((r, i) => {
    const x = 80 + i * 80;
    tfChip(ctx, x, resY, r.id, r.kind === "done" ? FLOW_COLORS.done : FLOW_COLORS.rejected, 66, 26);
    if (r.kind === "rej") {
      ctx.fillStyle = "#f85149"; ctx.font = "9px Segoe UI"; ctx.textAlign = "center";
      ctx.fillText(r.reason, x + 33, resY + 38); ctx.textAlign = "left";
    }
  });

  if (cfg.stopAt !== undefined && t >= cfg.stopAt) {
    ctx.fillStyle = "rgba(248,81,73,0.15)"; roundRect(ctx, 15, 58, w - 30, 28, 8); ctx.fill();
    ctx.fillStyle = "#f85149"; ctx.font = "bold 13px Segoe UI"; ctx.textAlign = "center";
    ctx.fillText("STOP REQUESTED — new work rejected, queued jobs draining", w / 2, 77);
    ctx.textAlign = "left";
  }

  tfStatus("queue " + qi + "/" + cfg.capacity + " · running " + running + "/" + cfg.workers +
    " · completed " + done.length + " · rejected " + rej.length);
}

function pipelineDef(cfg, explain) {
  return { kind: "pipeline", cfg, explain };
}

// ---- dedicated scenes ----
function sceneT09T10(ctx, w, h, t, policy) {
  const jobs = [
    { id: "J001", prio: 3 }, { id: "J002", prio: 1 },
    { id: "J003", prio: 2 }, { id: "J004", prio: 1 },
  ];
  const order = policy === "FCFS"
    ? jobs.map((j) => j.id)
    : [...jobs].sort((a, b) => a.prio - b.prio).map((j) => j.id);
  const cycle = 7;
  const p = t % cycle;
  const show = Math.min(jobs.length, Math.floor(p / 1.4) + 1);
  tfHeader(ctx, w, policy === "FCFS"
    ? "T09 FCFS — dispatch in arrival order, priority ignored"
    : "T10 Priority — lowest number first, ties by arrival",
    "Jobs arrive J001(p3), J002(p1), J003(p2), J004(p1)");
  ctx.fillStyle = "#d29922"; ctx.font = "12px Segoe UI";
  ctx.fillText("Arrival order:", 30, 70);
  jobs.forEach((j, i) => tfChip(ctx, 140 + i * 150, 55, j.id + " (p" + j.prio + ")", "#d29922", 130, 26));
  ctx.fillStyle = policy === "FCFS" ? "#58a6ff" : "#bc8cff"; ctx.font = "12px Segoe UI";
  ctx.fillText("Dispatch order:", 30, 130);
  order.forEach((id, i) => {
    const j = jobs.find((x) => x.id === id);
    const x = 140 + i * 150;
    if (i < show) {
      tfChip(ctx, x, 115, (i + 1) + ". " + id + " (p" + j.prio + ")", policy === "FCFS" ? "#58a6ff" : "#bc8cff", 130, 30);
    } else {
      ctx.strokeStyle = "#30363d"; ctx.setLineDash([4, 4]);
      roundRect(ctx, x, 115, 130, 30, 8); ctx.stroke(); ctx.setLineDash([]);
    }
  });
  ctx.fillStyle = "#8b949e"; ctx.font = "11px Segoe UI";
  ctx.fillText(policy === "FCFS"
    ? "FCFS ignores priority: J001, J002, J003, J004 run in arrival order."
    : "Priority reorders: J002(p1), J004(p1), J003(p2), J001(p3). Ties (J002 before J004) broken by arrival.",
    30, 175);
  tfStatus("revealing dispatch order…");
}

function sceneT11(ctx, w, h, t) {
  tfHeader(ctx, w, "T11 Shared counter under a lock — exact in every run",
    "100,000 locked increments × 3 runs — no updates lost");
  const cycle = 9;
  const p = t % cycle;
  const runIdx = Math.min(2, Math.floor(p / 3));
  const prog = Math.min(1, (p % 3) / 2.4);
  for (let r = 0; r < 3; r++) {
    const y = 66 + r * 62;
    ctx.fillStyle = canvasTheme().text; ctx.font = "12px Segoe UI";
    ctx.fillText("Run " + (r + 1), 30, y + 18);
    ctx.fillStyle = "#21262d"; roundRect(ctx, 90, y, 540, 26, 6); ctx.fill();
    const frac = r < runIdx ? 1 : (r === runIdx ? prog : 0);
    ctx.fillStyle = "#3fb950"; roundRect(ctx, 90, y, 540 * frac, 26, 6); ctx.fill();
    ctx.fillStyle = canvasTheme().text; ctx.font = "bold 12px monospace"; ctx.textAlign = "center";
    ctx.fillText(r <= runIdx ? String(Math.floor(frac * 100000)) : "waiting…", 360, y + 18);
    ctx.textAlign = "left";
    if (r < runIdx || (r === runIdx && prog >= 1)) {
      ctx.fillStyle = "#3fb950"; ctx.font = "bold 13px Segoe UI";
      ctx.fillText("= 100,000 exact ✓", 650, y + 18);
    }
  }
  tfStatus("each increment wrapped in a lock — counter exact every run");
}

function sceneT12(ctx, w, h, t) {
  tfHeader(ctx, w, "T12 File appender — one clean JSON line per job",
    "30 jobs append; the lock prevents mixed or torn lines");
  const prog = Math.min(1, (t % 8) / 6);
  const n = Math.floor(prog * 30);
  ctx.strokeStyle = "#30363d"; roundRect(ctx, 55, 55, 400, 235, 8); ctx.stroke();
  ctx.fillStyle = "#8b949e"; ctx.font = "10px monospace";
  for (let i = 0; i < n; i++) {
    ctx.fillText('{"id":"J' + String(i + 1).padStart(3, "0") + '","text":"OK"}', 66, 72 + i * 8);
  }
  ctx.fillStyle = "#3fb950"; ctx.font = "bold 15px Segoe UI";
  ctx.fillText(n + " / 30 valid lines", 490, 110);
  ctx.fillStyle = "#8b949e"; ctx.font = "12px Segoe UI";
  ctx.fillText("0 missing · 0 duplicates · 0 mixed", 490, 135);
  ctx.fillText("each line written under the file lock", 490, 155);
  tfStatus("appending line " + Math.min(n + 1, 30) + " of 30");
}

function sceneT13(ctx, w, h, t) {
  tfHeader(ctx, w, "T13 Resource pair — global lock order A→B prevents deadlock",
    "Two jobs each need locks A and B");
  const cycle = 9;
  const p = t % cycle;
  // phase map: J1 holds A (0-2), J1 holds A+B (2-4.5), J1 done (4.5-5.5),
  // J2 holds A (5.5-7), J2 holds A+B done (7-9)
  const aOpen = p < 0.5 || (p >= 4.5 && p < 5.5);
  const bOpen = p < 2 || (p >= 4.5 && p < 5.5) || p >= 7;
  const j1 = p < 4.5 ? "running" : "done ✓";
  const j2 = p < 5.5 ? "waiting for A" : (p < 7 ? "running" : "done ✓");
  drawLock(ctx, 120, 90, aOpen, "#ffa657", "A");
  drawLock(ctx, 260, 90, bOpen, "#ffa657", "B");
  ctx.fillStyle = "#8b949e"; ctx.font = "11px Segoe UI";
  ctx.fillText("Lock A", 108, 140); ctx.fillText("Lock B", 248, 140);
  tfChip(ctx, 420, 80, "J1  " + j1, p < 4.5 ? "#58a6ff" : "#3fb950", 180, 30);
  tfChip(ctx, 420, 130, "J2  " + j2, p < 5.5 ? "#d29922" : (p < 7 ? "#58a6ff" : "#3fb950"), 180, 30);
  ctx.fillStyle = "#8b949e"; ctx.font = "11px Segoe UI";
  ctx.fillText("Both jobs always take A first, then B — a common global order.", 60, 190);
  ctx.fillText("No circular wait is possible, so no deadlock; both finish every round < 5 s.", 60, 210);
  tfStatus("global order A→B — deadlock impossible");
}

function sceneT14(ctx, w, h, t) {
  tfHeader(ctx, w, "T14 Child IPC — parent talks to a helper over a pipe",
    "SEND \"ADD 7 5\" → child replies 12, exit 0; PID recorded");
  const cycle = 6;
  const p = (t % cycle) / cycle;
  const px = 120, cx = 620, y = 110;
  ctx.fillStyle = "#bc8cff"; roundRect(ctx, px, y, 130, 56, 8); ctx.fill();
  ctx.fillStyle = "#0d1117"; ctx.font = "bold 13px Segoe UI";
  ctx.fillText("parent (service)", px + 12, y + 34);
  ctx.fillStyle = "#bc8cff"; roundRect(ctx, cx, y, 150, 56, 8); ctx.fill();
  ctx.fillStyle = "#0d1117"; ctx.fillText("child (helper.py)", cx + 12, y + 34);
  drawArrow(ctx, px + 134, y + 20, cx - 6, y + 20, "#8b949e");
  drawArrow(ctx, cx - 6, y + 44, px + 134, y + 44, "#8b949e");
  ctx.fillStyle = "#8b949e"; ctx.font = "10px monospace";
  ctx.fillText("stdin pipe →", px + 140, y + 14);
  ctx.fillText("← stdout pipe", px + 140, y + 56);
  // travelling message
  const msgX = lerp(px + 134, cx - 10, Math.min(1, p * 2));
  if (p < 0.5) {
    ctx.fillStyle = "#d29922"; roundRect(ctx, msgX - 34, y + 12, 68, 18, 4); ctx.fill();
    ctx.fillStyle = "#0d1117"; ctx.font = "bold 10px monospace"; ctx.textAlign = "center";
    ctx.fillText("ADD 7 5", msgX, y + 25); ctx.textAlign = "left";
  }
  const repX = lerp(cx - 10, px + 134, Math.max(0, (p - 0.5) * 2));
  if (p >= 0.5) {
    ctx.fillStyle = "#3fb950"; roundRect(ctx, repX - 24, y + 36, 48, 18, 4); ctx.fill();
    ctx.fillStyle = "#0d1117"; ctx.font = "bold 10px monospace"; ctx.textAlign = "center";
    ctx.fillText("12", repX, y + 49); ctx.textAlign = "left";
  }
  ctx.fillStyle = p >= 0.5 ? "#3fb950" : "#8b949e"; ctx.font = "12px Segoe UI";
  ctx.fillText(p >= 0.5 ? "reply 12 · exit 0 · child PID recorded" : "child computing…", 120, 210);
  tfStatus("pipe request → reply → exit status collected");
}

function sceneT15(ctx, w, h, t) {
  tfHeader(ctx, w, "T15 Child fault tolerance — a failed child does not kill the service",
    "First child FAILS (exit 2); the next request still returns 12");
  const cycle = 8;
  const p = t % cycle;
  const first = p >= 1.5;   // first child done by 1.5s
  const second = p >= 4.5;  // second child done by 4.5s
  const px = 120, cx = 620, y = 90;
  ctx.fillStyle = "#bc8cff"; roundRect(ctx, px, y, 130, 50, 8); ctx.fill();
  ctx.fillStyle = "#0d1117"; ctx.font = "bold 13px Segoe UI";
  ctx.fillText("parent (service)", px + 12, y + 32);
  // child 1
  ctx.fillStyle = first ? "#f85149" : "#21262d";
  roundRect(ctx, cx, y - 25, 150, 50, 8); ctx.fill();
  ctx.strokeStyle = "#f85149"; ctx.stroke();
  ctx.fillStyle = first ? "#0d1117" : "#8b949e"; ctx.font = "12px Segoe UI";
  ctx.fillText(first ? "FAIL → exit 2 ✗" : "child 1 running…", cx + 12, y + 5);
  // child 2
  ctx.fillStyle = second ? "#3fb950" : "#21262d";
  roundRect(ctx, cx, y + 45, 150, 50, 8); ctx.fill();
  ctx.strokeStyle = "#3fb950"; ctx.stroke();
  ctx.fillStyle = second ? "#0d1117" : "#8b949e";
  ctx.fillText(second ? "ADD 7 5 → 12 ✓" : (first ? "child 2 running…" : "waiting…"), cx + 12, y + 75);
  ctx.fillStyle = "#3fb950"; ctx.font = "bold 13px Segoe UI";
  ctx.fillText("Service still running — no restart needed.", 120, 220);
  tfStatus(first ? (second ? "fault contained; next request succeeds" : "first child failed (exit 2)") : "launching first child…");
}

function sceneBudget(ctx, w, h, t, opts) {
  // opts: {title, sub, total, unitLabel, holdMib, waitMib, rejectMib, cycle}
  const cycle = opts.cycle || 12;
  const p = t % cycle;
  tfHeader(ctx, w, opts.title, opts.sub);
  // keyframes: [t0, used, note]
  const keys = [
    [0, 0, "idle"],
    [1, opts.holdMib, "hold " + opts.holdMib + " " + opts.unitLabel + " job (running)"],
    [3, opts.holdMib, opts.waitMib + " " + opts.unitLabel + " job WAITS (" + opts.holdMib + "+" + opts.waitMib + ">" + opts.total + ")"],
    [4.5, opts.holdMib, opts.rejectMib + " " + opts.unitLabel + " request REJECTED (>" + opts.total + ")"],
    [6, 0, "release " + opts.holdMib + " " + opts.unitLabel + " job"],
    [7, opts.waitMib, opts.waitMib + " " + opts.unitLabel + " job RUNS"],
    [9, 0, "done — usage back to 0"],
  ];
  let used = 0, note = "";
  for (const k of keys) if (p >= k[0]) { used = k[1]; note = k[2]; }
  const barX = 60, barY = 80, barW = w - 120, barH = 40;
  ctx.fillStyle = "#21262d"; roundRect(ctx, barX, barY, barW, barH, 8); ctx.fill();
  ctx.fillStyle = used > opts.total ? "#f85149" : (opts.color || "#79c0ff");
  roundRect(ctx, barX, barY, barW * (used / opts.total), barH, 8); ctx.fill();
  ctx.fillStyle = canvasTheme().text; ctx.font = "bold 14px Segoe UI"; ctx.textAlign = "center";
  ctx.fillText(used + " / " + opts.total + " " + opts.unitLabel + " used", barX + barW / 2, barY + 26);
  ctx.textAlign = "left";
  ctx.fillStyle = "#d29922"; ctx.font = "13px Segoe UI";
  ctx.fillText(note, 60, barY + 70);
  ctx.fillStyle = "#8b949e"; ctx.font = "11px Segoe UI";
  ctx.fillText("Hold gate: the held job keeps its budget until released; waiters block on the condition variable.", 60, barY + 95);
  tfStatus(note);
}

function sceneT17(ctx, w, h, t) {
  tfHeader(ctx, w, "T17 Benchmark — median elapsed / throughput per worker count",
    "9 raw runs reduced to 3 median rows");
  const rows = [
    { workers: 1, elapsed: 3.03, thr: 3.96 },
    { workers: 2, elapsed: 1.52, thr: 7.92 },
    { workers: 4, elapsed: 0.78, thr: 15.42 },
  ];
  const grow = Math.min(1, (t % 8) / 5);
  const maxE = 3.2, barW = 110, gap = 90, x0 = 130, baseY = h - 60;
  ctx.strokeStyle = "#30363d"; ctx.beginPath(); ctx.moveTo(x0 - 20, baseY); ctx.lineTo(w - 30, baseY); ctx.stroke();
  rows.forEach((d, i) => {
    const x = x0 + i * (barW + gap);
    const bh = (d.elapsed / maxE) * (baseY - 60) * grow;
    ctx.fillStyle = "#58a6ff"; roundRect(ctx, x, baseY - bh, barW, bh, 4); ctx.fill();
    ctx.fillStyle = canvasTheme().text; ctx.font = "12px Segoe UI"; ctx.textAlign = "center";
    ctx.fillText(d.workers + " workers", x + barW / 2, baseY + 18);
    ctx.fillText(d.elapsed.toFixed(2) + " s", x + barW / 2, baseY - bh - 8);
    ctx.fillStyle = "#8b949e"; ctx.font = "10px Segoe UI";
    ctx.fillText(d.thr.toFixed(1) + " j/s", x + barW / 2, baseY - bh - 22);
    ctx.textAlign = "left";
  });
  tfStatus("doubling workers ≈ halves elapsed time (wait-bound jobs overlap)");
}

function sceneT25(ctx, w, h, t) {
  tfHeader(ctx, w, "T25 CPU% vs RSS — CPU scales with work, memory stays flat",
    "90 CPU jobs; CPU% and RSS sampled before / during / after");
  const pts = [
    { inc: "1k", cpu: 8, rss: 45 }, { inc: "10k", cpu: 35, rss: 45 },
    { inc: "50k", cpu: 85, rss: 46 }, { inc: "100k", cpu: 98, rss: 46 },
  ];
  const grow = Math.min(1, (t % 8) / 5);
  const x0 = 90, y0 = 70, plotW = w - 160, plotH = 150;
  ctx.strokeStyle = "#30363d";
  ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x0, y0 + plotH); ctx.lineTo(x0 + plotW, y0 + plotH); ctx.stroke();
  // CPU line (rises)
  ctx.strokeStyle = "#58a6ff"; ctx.lineWidth = 2; ctx.beginPath();
  pts.forEach((p, i) => {
    const x = x0 + (i / (pts.length - 1)) * plotW;
    const y = y0 + plotH - (p.cpu / 100) * plotH * grow;
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.stroke();
  // RSS line (flat)
  ctx.strokeStyle = "#3fb950"; ctx.beginPath();
  pts.forEach((p, i) => {
    const x = x0 + (i / (pts.length - 1)) * plotW;
    const y = y0 + plotH - (p.rss / 100) * plotH * grow;
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.stroke();
  ctx.lineWidth = 1;
  pts.forEach((p, i) => {
    const x = x0 + (i / (pts.length - 1)) * plotW;
    ctx.fillStyle = "#8b949e"; ctx.font = "10px Segoe UI"; ctx.textAlign = "center";
    ctx.fillText(p.inc + " inc", x, y0 + plotH + 16);
    ctx.textAlign = "left";
  });
  ctx.fillStyle = "#58a6ff"; ctx.font = "12px Segoe UI";
  ctx.fillText("CPU% (rises with work)", x0 + 10, y0 + 10);
  ctx.fillStyle = "#3fb950";
  ctx.fillText("RSS ~45 MB (flat)", x0 + 10, y0 + 28);
  tfStatus("CPU time scales with increments; resident memory stays flat");
}

// ---- the 25 test definitions ----
const TEST_FLOW_DEFS = {
  T01: pipelineDef({
    title: "T01 Basic job lifecycle", sub: "One job: submitted → queued → started → completed, ordered timestamps",
    jobs: [{ id: "J001", type: "WAIT", prio: 0, dur: 1.6 }],
    workers: 1, capacity: 4, policy: "FCFS", horizon: 8,
  }, "A single job flows Submit → Queue → Worker → Result. Every transition emits an event with an ordered timestamp (SUBMITTED, QUEUED, STARTED, COMPLETED)."),

  T02: pipelineDef({
    title: "T02 Parameter validation", sub: "WAIT(-1) rejected INVALID_PARAMS; WAIT(100) completes",
    jobs: [
      { id: "J001", type: "WAIT", prio: 0, dur: 0.1, arriveAt: 0.2, invalid: true },
      { id: "J002", type: "WAIT", prio: 0, dur: 1.2 },
    ],
    workers: 1, capacity: 4, policy: "FCFS", horizon: 8, invalidFirst: true,
  }, "Invalid parameters are rejected at submission with a reason (INVALID_PARAMS); a valid job still completes. The service keeps running."),

  T03: pipelineDef({
    title: "T03 Unique job IDs", sub: "20 jobs submitted rapidly — every ID distinct, every job terminal",
    jobs: Array.from({ length: 20 }, (_, i) => ({ id: "J" + String(i + 1).padStart(3, "0"), type: "WAIT", prio: 0, dur: 0.8 })),
    workers: 2, capacity: 8, policy: "FCFS", interval: 0.25, horizon: 14,
  }, "20 jobs submitted in a burst each get a distinct ID (J001…J020) and reach a terminal state — no duplicates, no lost jobs."),

  T04: pipelineDef({
    title: "T04 Sequential execution — one worker", sub: "6 jobs on 1 worker: peak running = 1, never overlapping",
    jobs: Array.from({ length: 6 }, (_, i) => ({ id: "J" + String(i + 1).padStart(3, "0"), type: "WAIT", prio: 0, dur: 1.0 })),
    workers: 1, capacity: 6, policy: "FCFS", interval: 0.4, horizon: 12,
  }, "With one worker, jobs run one at a time: peak running = 1 and no two jobs overlap. The queue buffers the rest."),

  T05: pipelineDef({
    title: "T05 Parallel execution — three workers", sub: "6 jobs on 3 workers: peak running = 3, never exceeded",
    jobs: Array.from({ length: 6 }, (_, i) => ({ id: "J" + String(i + 1).padStart(3, "0"), type: "WAIT", prio: 0, dur: 1.2 })),
    workers: 3, capacity: 6, policy: "FCFS", interval: 0.3, horizon: 10,
  }, "Three workers pick up jobs simultaneously: peak running = 3 and it never exceeds the worker count. All six finish."),

  T06: pipelineDef({
    title: "T06 Bounded queue + hold gate", sub: "Capacity 2: two queued, one QUEUE_FULL rejection; release finishes the rest",
    jobs: [
      { id: "J001", type: "WAIT", prio: 0, dur: 1.2, hold: true },
      { id: "J002", type: "WAIT", prio: 0, dur: 1.0 },
      { id: "J003", type: "WAIT", prio: 0, dur: 1.0 },
      { id: "J004", type: "WAIT", prio: 0, dur: 1.0 },
    ],
    workers: 1, capacity: 2, policy: "FCFS", interval: 0.35, holdUntil: 4.0, horizon: 12,
  }, "The queue holds at most 2 jobs. A 3rd arrival is rejected QUEUE_FULL (not lost). J001 is held by the gate; releasing it lets the queued jobs run to completion."),

  T07: pipelineDef({
    title: "T07 Blocking workers — no polling", sub: "Idle workers block on a condition variable and wake instantly on arrival",
    jobs: [
      { id: "J001", type: "WAIT", prio: 0, dur: 1.0, arriveAt: 2.0 },
      { id: "J002", type: "WAIT", prio: 0, dur: 1.0, arriveAt: 4.0 },
    ],
    workers: 2, capacity: 4, policy: "FCFS", horizon: 10,
  }, "Idle workers BLOCK on a condition variable (no busy-wait, no polling). When a job arrives they wake immediately — watch the green wake flash — and run it."),

  T08: pipelineDef({
    title: "T08 Client tags matched to completions", sub: "100 tagged jobs — every tag matched to its completion (8 shown)",
    jobs: Array.from({ length: 8 }, (_, i) => ({ id: "J" + String(i + 1).padStart(3, "0"), type: "WAIT", prio: 0, dur: 0.7, tag: "c" + (i + 1) })),
    workers: 2, capacity: 8, policy: "FCFS", interval: 0.3, horizon: 10,
  }, "Each job carries a client tag. All 100 tags are matched to their 100 completions — no tag is lost or duplicated (the animation shows 8 of them)."),

  T09: { kind: "scene", explain: "FCFS dispatches strictly in arrival order: J001, J002, J003, J004 — priority is ignored. A running job is never interrupted (non-preemptive).", scene: (ctx, w, h, t) => sceneT09T10(ctx, w, h, t, "FCFS") },
  T10: { kind: "scene", explain: "Priority dispatches lowest-number-first: J002(p1), J004(p1), J003(p2), J001(p3). Ties (J002 before J004) are broken by arrival order. Non-preemptive.", scene: (ctx, w, h, t) => sceneT09T10(ctx, w, h, t, "PRIORITY") },

  T11: { kind: "scene", explain: "A shared counter incremented 100,000 times under a lock yields EXACTLY 100,000 in all three runs — no updates are lost.", scene: sceneT11 },
  T12: { kind: "scene", explain: "30 jobs each append one JSON line to a shared file under a lock: 30 valid records, none missing, duplicated, or mixed.", scene: sceneT12 },
  T13: { kind: "scene", explain: "Two jobs each need locks A and B. A common global order (always A, then B) makes circular wait impossible — both finish every round in under 5 s.", scene: sceneT13 },

  T14: { kind: "scene", explain: "The parent writes \"ADD 7 5\" to the child's stdin pipe and reads the reply 12 from stdout. The child PID and exit status (0) are recorded.", scene: sceneT14 },
  T15: { kind: "scene", explain: "The first child fails with exit code 2. The service does NOT restart — the next request still returns 12. Faults are contained to the failed job.", scene: sceneT15 },

  T16: { kind: "scene", explain: "Logical budget = 4 units. A 2-unit job holds 2; another 2-unit job WAITS (2+2 fits only after release); a 5-unit request is REJECTED as impossible (>4). Usage returns to 0.",
    scene: (ctx, w, h, t) => sceneBudget(ctx, w, h, t, { title: "T16 Resource gate — 4 logical units", sub: "hold 2 · wait 2 · reject 5 · release → run", total: 4, unitLabel: "units", holdMib: 2, waitMib: 2, rejectMib: 5, color: "#f778ba" }) },

  T17: { kind: "scene", explain: "Benchmark medians: 1 worker ≈ 3.03 s (3.96 j/s), 2 workers ≈ 1.52 s (7.92 j/s), 4 workers ≈ 0.78 s (15.42 j/s). Doubling workers roughly halves elapsed time.", scene: sceneT17 },

  T18: pipelineDef({
    title: "T18 Graceful stop — drain, then exit", sub: "New work rejected; queued jobs drain; workers join; zero waiting/running",
    jobs: [
      { id: "J001", type: "WAIT", prio: 0, dur: 1.0 },
      { id: "J002", type: "WAIT", prio: 0, dur: 1.0 },
      { id: "J003", type: "WAIT", prio: 0, dur: 1.0 },
      { id: "J004", type: "WAIT", prio: 0, dur: 1.0, arriveAt: 3.2 },
    ],
    workers: 1, capacity: 4, policy: "FCFS", interval: 0.3, stopAt: 2.5, horizon: 12,
  }, "Graceful stop: new submissions are rejected (SHUTTING_DOWN), accepted jobs drain, workers join, files close. The final log shows zero waiting and zero running."),

  T19: { kind: "scene", explain: "Unlocked increments LOSE updates (counter ends below 200); the locked counter ends at EXACTLY 200. The lock is what makes the result exact.", scene: sceneT19 },
  T20: { kind: "scene", explain: "Circular wait: J1 holds A and waits for B; J2 holds B and waits for A → deadlock. A timeout breaks the cycle; a common lock order prevents it entirely.", scene: sceneT20 },

  T21: { kind: "scene", explain: "Scaling: throughput rises ~linearly to 4 workers (3.96 → 15.4 j/s) then FLATTENS at 8 (17.0). Wait-bound jobs already overlap at 4 workers; extra workers add overhead.", scene: sceneT21 },
  T22: { kind: "scene", explain: "CPU-bound jobs are lock/GIL-bound: 4 workers do NOT speed them up. File-I/O jobs overlap on waits: 4 workers nearly cut elapsed time. CPU-bound vs I/O-bound concurrency.", scene: sceneT22 },
  T23: { kind: "scene", explain: "Memory budget = 8 MiB. Holding 6 MiB makes a 4 MiB job WAIT; a 9 MiB request is REJECTED (>8). Release frees the budget so the 4 MiB job runs, then usage returns to 0.",
    scene: (ctx, w, h, t) => sceneBudget(ctx, w, h, t, { title: "T23 Memory budget — 8 MiB", sub: "hold 6 · wait 4 · reject 9 · release → run", total: 8, unitLabel: "MiB", holdMib: 6, waitMib: 4, rejectMib: 9, color: "#79c0ff" }) },
  T24: { kind: "scene", explain: "Fault injection [success, error, success] twice → 4 successful sums of 12 and 2 child exits with code 2. Only failed jobs error; the service keeps running.", scene: sceneT24 },
  T25: { kind: "scene", explain: "CPU% scales with the amount of work (8% → 98% as increments grow); resident memory (RSS ≈ 45 MB) stays flat. CPU time is the cost driver, not memory.", scene: sceneT25 },
};

// extra scenes that need their own function bodies
function sceneT19(ctx, w, h, t) {
  tfHeader(ctx, w, "T19 Unlocked vs locked — lost updates vs exact",
    "200 increments from 2 threads; unlocked loses updates, locked is exact");
  const prog = Math.min(1, (t % 6) / 4);
  const locked = Math.floor(prog * 200);
  const unlocked = Math.floor(prog * 200 * 0.72);
  const rows = [
    { label: "UNLOCKED", val: unlocked, target: 200, color: "#f85149" },
    { label: "LOCKED", val: locked, target: 200, color: "#3fb950" },
  ];
  rows.forEach((r, i) => {
    const y = 80 + i * 80;
    ctx.fillStyle = r.color; ctx.font = "bold 13px Segoe UI";
    ctx.fillText(r.label, 40, y + 18);
    ctx.fillStyle = "#21262d"; roundRect(ctx, 140, y, 520, 28, 6); ctx.fill();
    ctx.fillStyle = r.color; roundRect(ctx, 140, y, 520 * (r.val / r.target), 28, 6); ctx.fill();
    ctx.fillStyle = canvasTheme().text; ctx.font = "bold 13px monospace"; ctx.textAlign = "center";
    ctx.fillText(String(r.val), 400, y + 19); ctx.textAlign = "left";
    ctx.fillStyle = "#8b949e"; ctx.font = "12px Segoe UI";
    ctx.fillText("target 200", 680, y + 18);
  });
  ctx.fillStyle = prog >= 1 ? "#f85149" : "#8b949e"; ctx.font = "12px Segoe UI";
  ctx.fillText(prog >= 1 ? "Unlocked ends BELOW 200 — updates were lost. Locked ends at exactly 200." : "running…", 40, 250);
  tfStatus("unlocked " + unlocked + " / locked " + locked + " (target 200)");
}

function sceneT20(ctx, w, h, t) {
  tfHeader(ctx, w, "T20 Circular wait → deadlock, then resolution",
    "J1 holds A wants B · J2 holds B wants A — timeout breaks the cycle");
  const cycle = 10;
  const p = t % cycle;
  const deadlocked = p >= 2 && p < 5;
  const resolved = p >= 5;
  // two jobs, two locks
  ctx.fillStyle = deadlocked ? "#f85149" : "#58a6ff";
  roundRect(ctx, 80, 90, 150, 44, 8); ctx.fill();
  ctx.fillStyle = "#0d1117"; ctx.font = "12px Segoe UI";
  ctx.fillText("J1 holds A, wants B", 90, 116);
  ctx.fillStyle = deadlocked ? "#f85149" : "#bc8cff";
  roundRect(ctx, 520, 90, 150, 44, 8); ctx.fill();
  ctx.fillStyle = "#0d1117"; ctx.fillText("J2 holds B, wants A", 530, 116);
  drawLock(ctx, 300, 80, resolved, "#ffa657", "A");
  drawLock(ctx, 380, 140, resolved, "#ffa657", "B");
  if (deadlocked) {
    ctx.strokeStyle = "#f85149"; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(230, 112); ctx.lineTo(296, 100); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(520, 130); ctx.lineTo(456, 158); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(380, 140); ctx.lineTo(330, 124); ctx.stroke();
    ctx.lineWidth = 1;
    ctx.fillStyle = "#f85149"; ctx.font = "bold 13px Segoe UI"; ctx.textAlign = "center";
    ctx.fillText("DEADLOCK — each waits for the other", w / 2, 210); ctx.textAlign = "left";
  } else if (resolved) {
    ctx.fillStyle = "#3fb950"; ctx.font = "bold 13px Segoe UI"; ctx.textAlign = "center";
    ctx.fillText("Timeout broke the cycle — both jobs complete. A common lock order prevents it entirely.", w / 2, 210);
    ctx.textAlign = "left";
  } else {
    ctx.fillStyle = "#8b949e"; ctx.font = "12px Segoe UI"; ctx.textAlign = "center";
    ctx.fillText("J1 grabs A, J2 grabs B — both then wait for the other's lock…", w / 2, 210);
    ctx.textAlign = "left";
  }
  tfStatus(deadlocked ? "circular wait — deadlock" : resolved ? "resolved — both complete" : "approaching circular wait");
}

function sceneT21(ctx, w, h, t) {
  experiment.phase = Math.floor(t * 60) % 600;
  expT21(ctx, w, h);
}
function sceneT22(ctx, w, h, t) {
  experiment.phase = Math.floor(t * 60) % 600;
  expT22(ctx, w, h);
}
function sceneT24(ctx, w, h, t) {
  experiment.phase = Math.floor(t * 60) % 400;
  expT24(ctx, w, h);
}

// ---- selection + rendering ----
function testFlowSelect(tid) {
  testFlow.current = tid;
  testFlow.t = 0;
  testFlow.status = "";
  const def = TEST_FLOW_DEFS[tid];
  testFlow.sim = (def && def.kind === "pipeline") ? buildPipeline(def.cfg) : null;
  document.querySelectorAll("[data-tf]").forEach((b) =>
    b.style.borderColor = b.dataset.tf === tid ? "#58a6ff" : "#30363d");
}

function testFlowRender() {
  const canvas = document.getElementById("testFlowCanvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const w = canvas.width, h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = canvasTheme().bg; ctx.fillRect(0, 0, w, h);
  if (!testFlow.current || !TEST_FLOW_DEFS[testFlow.current]) {
    ctx.fillStyle = "#8b949e"; ctx.font = "13px Segoe UI"; ctx.textAlign = "center";
    ctx.fillText("Pick a test (T01–T25) below to watch exactly how it works.", w / 2, h / 2);
    ctx.textAlign = "left";
    return;
  }
  testFlow.t += (1 / 60) * pipeline.speed;
  testFlow.status = "";
  const def = TEST_FLOW_DEFS[testFlow.current];
  if (def.kind === "pipeline") renderPipelineScene(ctx, w, h, testFlow.sim, def.cfg, testFlow.t);
  else def.scene(ctx, w, h, testFlow.t);
  const el = document.getElementById("testFlowNarration");
  if (el) el.textContent = def.explain + (testFlow.status ? "   ·   " + testFlow.status : "");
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
  testFlowRender();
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
  // all-25-tests flow grid
  const tfGrid = document.getElementById("testFlowGrid");
  if (tfGrid) {
    Object.keys(TEST_FLOW_DEFS).forEach((tid) => {
      const b = document.createElement("button");
      b.dataset.tf = tid;
      b.textContent = TF_LABELS[tid] || tid;
      b.title = TEST_FLOW_DEFS[tid].explain;
      b.addEventListener("click", () => testFlowSelect(tid));
      tfGrid.appendChild(b);
    });
    document.getElementById("tfClear").addEventListener("click", () => testFlowSelect(null));
  }
  lastFrame = performance.now();
  requestAnimationFrame(frame);
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", wireFlow);
} else {
  wireFlow();
}