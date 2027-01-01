// Small charts in SVG. Labels are set as text, never as HTML, because sender names are written by strangers.

const SVG = "http://www.w3.org/2000/svg";

function s(tag, attributes, ...children) {
  const node = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes || {})) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

let tip;
function showTip(target, title, lines) {
  if (!tip) {
    tip = document.createElement("div");
    tip.className = "tip";
    document.body.append(tip);
  }
  const strong = document.createElement("strong");
  strong.textContent = lines[0];
  tip.replaceChildren(strong, ...[...lines.slice(1), title].map((text) => {
    const line = document.createElement("div");
    line.textContent = text;
    return line;
  }));
  tip.hidden = false;
  const box = target.getBoundingClientRect(), own = tip.getBoundingClientRect();
  tip.style.left = `${Math.min(Math.max(8, box.left + box.width / 2 - own.width / 2), innerWidth - own.width - 8)}px`;
  tip.style.top = `${Math.max(8, box.top - own.height - 8)}px`;
}
function hideTip() {
  if (tip) tip.hidden = true;
}

function ticks(largest) {
  const rough = Math.max(largest, 1) / 3, power = 10 ** Math.floor(Math.log10(rough));
  const step = Math.max([1, 2, 5, 10].find((n) => n * power >= rough) * power, 1);
  const all = [];
  for (let value = 0; value < largest + step; value += step) all.push(value);
  return all;
}

// A column with a rounded top and a square foot.
function columnPath(x, y, width, height) {
  const r = Math.min(4, width / 2, height);
  return `M${x} ${y + height}V${y + r}Q${x} ${y} ${x + r} ${y}H${x + width - r}Q${x + width} ${y} ${x + width} ${y + r}V${y + height}Z`;
}

/** Columns, with the parts of each one stacked. rows: [{label, title, parts: [number]}], series: [{name, color}] */
export function columns(rows, series, { every = 1, name, width: WIDTH = 860 }) {
  const height = 210, left = 44, bottom = 26, top = 8;
  const marks = ticks(Math.max(...rows.map((row) => row.parts.reduce((a, b) => a + b, 0))));
  const most = marks.at(-1), plot = height - top - bottom;
  const y = (value) => top + plot * (1 - value / most);
  const slot = (WIDTH - left) / rows.length, width = Math.min(24, slot - 2);
  const chart = s("svg", { viewBox: `0 0 ${WIDTH} ${height}`, role: "img", "aria-label": name, class: "chart" });
  for (const value of marks) {
    chart.append(
      s("line", { x1: left, x2: WIDTH, y1: y(value), y2: y(value), class: value ? "grid" : "axis" }),
      s("text", { x: left - 8, y: y(value) + 4, class: "tick end" }, value.toLocaleString()),
    );
  }
  rows.forEach((row, i) => {
    const x = left + slot * i + (slot - width) / 2;
    const group = s("g", { class: "mark", tabindex: 0 });
    group.append(s("rect", { x: left + slot * i, y: top, width: slot, height: plot, fill: "transparent" }));
    let base = 0;
    const last = row.parts.findLastIndex((part) => part > 0);
    row.parts.forEach((part, p) => {
      if (!part) return;
      const from = y(base), to = y(base + part), gap = p < last ? 2 : 0;
      const tall = Math.max(from - to - gap, 1);
      const color = `var(${series[p].color})`;
      group.append(
        p === last
          ? s("path", { d: columnPath(x, from - tall, width, tall), fill: color })
          : s("rect", { x, y: from - tall, width, height: tall, fill: color }),
      );
      base += part;
    });
    const lines = row.parts.map((part, p) => `${part.toLocaleString()} ${series[p].name.toLowerCase()}`);
    const show = () => showTip(group, row.title || row.label, lines);
    group.addEventListener("pointerenter", show);
    group.addEventListener("focus", show);
    group.addEventListener("pointerleave", hideTip);
    group.addEventListener("blur", hideTip);
    chart.append(group);
    if (i % every === 0) {
      chart.append(s("text", { x: left + slot * (i + 0.5), y: height - 8, class: "tick middle" }, row.label));
    }
  });
  return chart;
}

/** One bar per row with its number at the end. rows: [{label, value}] */
export function bars(rows) {
  const most = Math.max(...rows.map((row) => row.value), 1);
  const list = document.createElement("div");
  list.className = "bars";
  for (const row of rows) {
    const label = document.createElement("span"), track = document.createElement("span"), value = document.createElement("span");
    label.textContent = row.label;
    label.className = "bar-label";
    label.title = row.label;
    const bar = document.createElement("i");
    bar.style.width = `${(row.value / most) * 100}%`;
    bar.hidden = !row.value;
    track.append(bar);
    track.className = "bar-track";
    value.textContent = row.value.toLocaleString();
    value.className = "bar-value";
    list.append(label, track, value);
  }
  return list;
}

export function legend(series) {
  const box = document.createElement("div");
  box.className = "legend";
  for (const one of series) {
    const item = document.createElement("span"), key = document.createElement("i");
    key.style.background = `var(${one.color})`;
    item.append(key, one.name);
    box.append(item);
  }
  return box;
}
