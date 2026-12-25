// Rebuilds the state of a run from its trace events. The live view, the trace
// window and the comparison all use this, so they can only show what happened.

export function newRun(meta) {
  return { meta, state: "accepting", open: true, jobs: new Map(), workers: new Map(), rejections: [], events: [], used: 0, settings: meta.settings,
    count: { waiting: 0, running: 0, finished: 0 }, series: { waiting: [], running: [], finished: [] } };
}

// How each event changes the number of waiting, running and finished jobs.
const STEP = { "job.queued": { waiting: 1 }, "job.running": { waiting: -1, running: 1 }, "job.completed": { running: -1, finished: 1 }, "job.failed": { running: -1, finished: 1 } };

export function apply(run, e) {
  run.events.push(e);
  const d = e.data, job = run.jobs.get(e.job_id), worker = run.workers.get(e.worker_id);
  switch (e.event) {
    case "engine.started":
      run.settings = d;
      for (let n = 1; n <= d.workers; n++) run.workers.set(`W${n}`, { job: null });
      break;
    case "engine.draining": run.state = "draining"; break;
    case "engine.stopped": run.state = "stopped"; break;
    case "gate.opened": run.open = true; break;
    case "gate.closed": run.open = false; break;
    case "job.queued":
      run.jobs.set(e.job_id, { ...d, id: e.job_id, name: d.tag || e.job_id.split("-").pop(), seq: run.jobs.size + 1, state: "Queued", queued: e.t_ms });
      break;
    case "job.running": Object.assign(job, { state: "Running", worker: e.worker_id, started: e.t_ms }); worker.job = job; break;
    case "job.held": job.held = true; break;
    case "job.released": job.held = false; break;
    case "job.completed": case "job.failed":
      Object.assign(job, { state: e.event === "job.failed" ? "Failed" : "Completed", finished: e.t_ms, result: d.result, error: d.error });
      worker.job = null;
      break;
    case "job.rejected": run.rejections.push({ ...d, t: e.t_ms }); break;
    case "budget.reserved": case "budget.released": run.used = d.used; break;
  }
  const change = STEP[e.event];
  for (const key in change) run.series[key].push([e.t_ms, run.count[key] += change[key]]);
}

export function waiting(run) {
  const jobs = [...run.jobs.values()].filter((j) => j.state === "Queued");
  return run.settings?.policy === "priority" ? jobs.sort((a, b) => a.priority - b.priority || a.seq - b.seq) : jobs;
}

export function resultText(job) {
  if (job.error) return job.error;
  const r = job.result || {};
  if ("sum" in r) return `sum ${r.sum}, exit code ${r.exit_code}`;
  if ("waited_ms" in r) return `waited ${r.waited_ms} ms`;
  if ("increments" in r) return `${r.increments.toLocaleString("en-US")} increments`;
  if ("file" in r) return `appended to ${r.file}`;
  if ("cycles" in r) return `${r.cycles} cycles of ${r.bytes_per_cycle} bytes`;
  if ("requested_order" in r) return `locks A and B, asked for ${r.requested_order}`;
  return "";
}

const policy = (p) => p === "priority" ? "priority scheduling" : "FCFS";
export function describe(e, name) {
  const d = e.data;
  switch (e.event) {
    case "engine.started": return `${d.workers} worker${d.workers === 1 ? "" : "s"}, ${d.capacity} waiting slots, ${policy(d.policy)}, budget ${d.budget} ${d.budget_unit}`;
    case "engine.draining": return `Stop requested: ${d.waiting} waiting and ${d.running} running jobs will still finish`;
    case "engine.stopped": return `Stopped with ${d.waiting} waiting and ${d.running} running jobs`;
    case "worker.waiting": return "Nothing to do: blocked on the condition variable";
    case "worker.woke": return "Woken up";
    case "worker.finished": return "No work left, thread ends";
    case "worker.joined": return "Thread joined";
    case "files.closed": return d.closed ? "The shared file was closed" : "No file was open";
    case "gate.closed": return "Dispatch held";
    case "gate.opened": return `Dispatch released with ${d.waiting} jobs waiting`;
    case "job.queued": return `${d.type} ${JSON.stringify(d.params)}, priority ${d.priority}${d.units ? `, needs ${d.units} of the budget` : ""}; ${d.waiting} waiting`;
    case "job.running": return `Dispatched at priority ${d.priority}; ${d.running} running, ${d.waiting} waiting`;
    case "job.held": return "Held on the worker until released";
    case "job.released": return "Released";
    case "job.completed": return resultText({ result: d.result }) || "Completed";
    case "job.failed": return d.error;
    case "job.rejected": return `${d.tag ? d.tag + ": " : ""}${d.reason}`;
    case "budget.reserved": return `Took ${d.units}; ${d.used} of ${d.limit} in use`;
    case "budget.released": return `Gave back ${d.units}; ${d.used} of ${d.limit} in use`;
    case "child.started": return `Parent PID ${d.parent_pid} started child PID ${d.child_pid} (${d.ipc})`;
    case "child.exited": return `Child PID ${d.child_pid} exited with code ${d.exit_code}; reply ${JSON.stringify(d.reply)}`;
    case "file.appended": return `One line added to ${d.file}`;
    case "lock.wanted": return `Asked for the locks in the order ${d.requested_order}`;
    case "lock.requested": return `Requests ${d.resource}${d.holding ? ` while holding ${d.holding}` : ""}`;
    case "lock.acquired": return `Acquired ${d.resource}`;
    case "lock.released": return `Released ${d.resource}`;
    case "lock.timeout": return `Gave up on ${d.resource} after ${d.timeout_ms} ms and releases ${d.holding}`;
    case "race.round": return `Round ${d.round}: both read ${d.read_by_t1}, both write ${d.both_write}`;
    case "race.finished": return `Counter is ${d.counter}, expected ${d.expected}`;
    default: return Object.entries(d).map(([k, v]) => `${k} ${typeof v === "object" ? JSON.stringify(v) : v}`).join(", ");
  }
}
