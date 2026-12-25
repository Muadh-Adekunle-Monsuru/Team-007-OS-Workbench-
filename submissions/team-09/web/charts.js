// Small SVG charts. Each one takes a container element and plain data.

const NS = "http://www.w3.org/2000/svg";
const tip = document.getElementById("tooltip");

function svg(tag, attributes = {}, text) {
  const node = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attributes)) node.setAttribute(k, v);
  if (text !== undefined) node.textContent = text;
  return node;
}

export function showTip(event, text) {
  tip.textContent = text;
  tip.hidden = false;
  const box = tip.getBoundingClientRect();
  tip.style.left = Math.max(8, Math.min(event.clientX + 14, innerWidth - box.width - 8)) + "px";
  tip.style.top = Math.max(8, Math.min(event.clientY + 14, innerHeight - box.height - 8)) + "px";
}
export const hideTip = () => { tip.hidden = true; };

function hover(node, text) {
  node.addEventListener("pointermove", (e) => showTip(e, text()));
  node.addEventListener("pointerleave", hideTip);
}

function niceStep(range, ticks) {
  const raw = range / ticks, power = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw);
}

const width = (box) => Math.max(260, box.clientWidth || 600);
export const number = (v) => v === null || v === undefined ? "–" : Number(v).toLocaleString("en-US", { maximumFractionDigits: Math.abs(v) < 10 ? 3 : 1 });

// Bars grouped by category. series: [{name, color}], rows: [{label, values: [..], tip: [..]}]
export function bars(box, { rows, series, unit }) {
  const w = width(box), h = 210, top = 22, bottom = 26, inner = h - top - bottom;
  const max = Math.max(...rows.flatMap((r) => r.values)) || 1;
  const root = svg("svg", { class: "plot", viewBox: `0 0 ${w} ${h}`, height: h, role: "img" });
  root.append(svg("line", { class: "axis", x1: 0, x2: w, y1: h - bottom, y2: h - bottom }));
  const slot = w / rows.length, bar = Math.min(48, (slot - 24) / series.length - 2);
  rows.forEach((row, i) => {
    const start = slot * i + (slot - series.length * (bar + 2) + 2) / 2;
    row.values.forEach((value, s) => {
      const tall = Math.max(2, inner * value / max), x = start + s * (bar + 2), y = h - bottom - tall, r = Math.min(4, tall);
      const shape = svg("path", { fill: series[s].color,
        d: `M${x} ${h - bottom}V${y + r}q0 ${-r} ${r} ${-r}h${bar - 2 * r}q${r} 0 ${r} ${r}V${h - bottom}z` });
      hover(shape, () => `${row.label}${series.length > 1 ? ", " + series[s].name : ""}\n${number(value)} ${unit}${row.tip ? "\n" + row.tip[s] : ""}`);
      root.append(shape, svg("text", { class: "value", x: x + bar / 2, y: y - 6, "text-anchor": "middle" }, number(value)));
    });
    root.append(svg("text", { x: slot * (i + .5), y: h - 8, "text-anchor": "middle" }, row.label));
  });
  box.replaceChildren(root);
}

// One line over time, with the busy phase marked. points: [{x, y, tip}]
export function line(box, { points, color, unit, from, to }) {
  const w = width(box), h = 210, left = 46, top = 12, bottom = 28;
  const maxX = points.at(-1).x, step = niceStep(Math.max(...points.map((p) => p.y)) || 1, 4), maxY = step * Math.ceil((Math.max(...points.map((p) => p.y)) || 1) / step);
  const X = (v) => left + (w - left - 8) * v / maxX, Y = (v) => h - bottom - (h - top - bottom) * v / maxY;
  const root = svg("svg", { class: "plot", viewBox: `0 0 ${w} ${h}`, height: h, role: "img" });
  root.append(svg("rect", { x: X(from), y: top, width: Math.max(2, X(to) - X(from)), height: h - top - bottom, fill: "var(--spark-fill)", opacity: .55 }));
  for (let v = 0; v <= maxY + 1e-9; v += step) root.append(svg("line", { class: "grid", x1: left, x2: w - 8, y1: Y(v), y2: Y(v) }), svg("text", { x: left - 6, y: Y(v) + 4, "text-anchor": "end" }, number(v)));
  const seconds = niceStep(maxX / 1000, 5);
  for (let s = 0; s * 1000 <= maxX; s += seconds) root.append(svg("text", { x: X(s * 1000), y: h - 8, "text-anchor": "middle" }, `${number(s)} s`));
  root.append(svg("path", { d: points.map((p, i) => `${i ? "L" : "M"}${X(p.x)} ${Y(p.y)}`).join(""), fill: "none", stroke: color, "stroke-width": 2, "stroke-linejoin": "round" }));
  const cross = svg("line", { class: "axis", y1: top, y2: h - bottom, visibility: "hidden" }), dot = svg("circle", { r: 5, fill: color, stroke: "var(--card)", "stroke-width": 2, visibility: "hidden" });
  const area = svg("rect", { x: left, y: 0, width: w - left, height: h, fill: "transparent" });
  area.addEventListener("pointermove", (e) => {
    const at = (e.clientX - root.getBoundingClientRect().left) * w / root.getBoundingClientRect().width;
    const p = points.reduce((a, b) => Math.abs(X(b.x) - at) < Math.abs(X(a.x) - at) ? b : a);
    for (const [k, v] of [["x1", X(p.x)], ["x2", X(p.x)], ["visibility", "visible"]]) cross.setAttribute(k, v);
    for (const [k, v] of [["cx", X(p.x)], ["cy", Y(p.y)], ["visibility", "visible"]]) dot.setAttribute(k, v);
    showTip(e, `${number(p.y)} ${unit}\n${p.tip}`);
  });
  area.addEventListener("pointerleave", () => { hideTip(); cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); });
  root.append(cross, dot, area);
  box.replaceChildren(root);
}

// How many jobs were waiting, running or finished during a run. points: [[time, count]]
export function spark(box, points, what, to) {
  const w = width(box), h = 84, base = h - 10, from = points[0]?.[0] ?? 0, end = Math.max(to, from + 1), max = Math.max(1, ...points.map((p) => p[1]));
  const X = (t) => w * (t - from) / (end - from), Y = (v) => base - (base - 26) * v / max;
  const root = svg("svg", { class: "plot", viewBox: `0 0 ${w} ${h}`, height: h, role: "img", "aria-label": `Number of ${what} jobs over the run` });
  let path = `M0 ${Y(0)}`;
  for (const [t, v] of points) path += `H${X(t).toFixed(1)}V${Y(v).toFixed(1)}`;
  path += `H${w}`;
  const id = `fill-${what}`, fade = svg("linearGradient", { id, x1: 0, y1: 0, x2: 0, y2: 1 });
  fade.append(svg("stop", { offset: 0, "stop-color": "var(--spark-fill)" }), svg("stop", { offset: 1, "stop-color": "var(--spark-fill)", "stop-opacity": .15 }));
  root.append(fade, svg("path", { d: `${path}V${h}H0z`, fill: `url(#${id})` }), svg("path", { class: "spark-line", d: path }));
  if (points.length) {
    const [t, v] = points.find((p) => p[1] === max) || points[0], x = Math.min(w - 9, Math.max(9, X(t))), left = x > w - 70;
    root.append(svg("circle", { class: "spark-ring", cx: x, cy: Y(v), r: 5 }), svg("circle", { class: "spark-dot", cx: x, cy: Y(v), r: 2 }),
      svg("text", { class: "peak", x: x + (left ? -10 : 10), y: Y(v) - 8, "text-anchor": left ? "end" : "start" }, `peak ${max}`));
    root.addEventListener("pointermove", (e) => {
      const r = root.getBoundingClientRect(), at = from + (end - from) * (e.clientX - r.left) / r.width, now = points.findLast((p) => p[0] <= at);
      showTip(e, `${now ? now[1] : 0} ${what}\n${number(at - from)} ms after the first change`);
    });
    root.addEventListener("pointerleave", hideTip);
  }
  box.replaceChildren(root);
}

// Which worker ran which job, and when.
export function timeline(box, run, now, range) {
  const jobs = [...run.jobs.values()].filter((j) => j.started !== undefined);
  if (!jobs.length) { box.replaceChildren(Object.assign(document.createElement("p"), { className: "empty", textContent: "Jobs appear here when a worker starts them." })); return; }
  const w = width(box), left = 40, row = 28, lanes = [...run.workers.keys()], h = lanes.length * row + 26;
  const from = Math.min(...jobs.map((j) => j.started)), to = from + (range || Math.max(...jobs.map((j) => j.finished ?? now), from + 1) - from);
  const X = (t) => left + (w - left - 10) * (t - from) / (to - from);
  const root = svg("svg", { class: "plot", viewBox: `0 0 ${w} ${h}`, height: h, role: "img", "aria-label": "Timeline of jobs per worker" });
  const step = niceStep(to - from, 6);
  for (let t = 0; t <= to - from + 1e-9; t += step) root.append(svg("line", { class: "grid", x1: X(from + t), x2: X(from + t), y1: 0, y2: h - 22 }), svg("text", { x: X(from + t), y: h - 6, "text-anchor": !t ? "start" : X(from + t) > w - 40 ? "end" : "middle" }, `${number(t)} ms`));
  lanes.forEach((name, i) => root.append(svg("text", { x: 0, y: i * row + 18 }, name)));
  for (const job of jobs) {
    const x = X(job.started), wide = Math.max(2, X(job.finished ?? now) - x - 1), y = lanes.indexOf(job.worker) * row + 3;
    const bar = svg("rect", { x, y, width: wide, height: row - 8, rx: Math.min(4, wide / 2), fill: job.state === "Failed" ? "var(--card)" : `var(--${job.type})`,
      stroke: job.state === "Failed" ? "var(--bad)" : "none", "stroke-width": 2 });
    hover(bar, () => `${job.name}: ${job.type}, ${job.state.toLowerCase()}\npriority ${job.priority}, ${job.worker}\n` +
      `started ${number(job.started)} ms${job.finished === undefined ? "" : `, ran ${number(job.finished - job.started)} ms`}${job.error ? "\n" + job.error : ""}`);
    root.append(bar);
    if (wide > job.name.length * 8 + 10) root.append(svg("text", { class: job.state === "Failed" ? "value" : "bar-label", x: x + 6, y: y + 14 }, job.name));
  }
  box.replaceChildren(root);
}
