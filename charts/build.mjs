// Builds the README charts from charts/data.json: one light and one dark SVG per chart.
//
//   node charts/build.mjs
//
// No dependencies. Bars are at most 24px thick with a 4px rounded end and a square baseline, touching
// bars are split by a 2px surface gap, text uses text colours only, and every chart has a data table in
// the README. The two series colours pass a colour-vision check in both modes; the light orange sits
// under 3:1 on white, so every bar carries a visible value label.
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const data = JSON.parse(readFileSync(join(here, "data.json"), "utf8"));

const THEMES = {
  light: { surface: "#ffffff", border: "#d0d7de", text: "#191919", muted: "#57606a", base: "#8c959f", s1: "#257de0", s2: "#f47230" },
  dark: { surface: "#161b22", border: "#30363d", text: "#e6edf3", muted: "#9da7b3", base: "#6e7681", s1: "#338ced", s2: "#e76624" },
};
const FONT = `-apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans", Helvetica, Arial, sans-serif`;
const W = 760;
const PAD = 28;
const LABEL_W = 300;
const X0 = PAD + LABEL_W;
const X1 = W - PAD - 88; // room for the value label after the longest bar

const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const fmt = (v, d = 0) => (d > 0 ? v.toFixed(d) : Math.round(v).toLocaleString("en-US"));

/** A horizontal bar from x0 with a square baseline end and a 4px rounded data end. */
function bar(x0, y, w, h, fill) {
  const r = Math.min(4, w / 2, h / 2);
  const x1 = x0 + w;
  return `<path d="M${x0},${y} H${x1 - r} Q${x1},${y} ${x1},${y + r} V${y + h - r} Q${x1},${y + h} ${x1 - r},${y + h} H${x0} Z" fill="${fill}"/>`;
}

function frame(t, height, title, subtitle, body) {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${height}" viewBox="0 0 ${W} ${height}" role="img" aria-labelledby="t d">
<title id="t">${esc(title)}</title>
<desc id="d">${esc(subtitle)}</desc>
<rect x="0.5" y="0.5" width="${W - 1}" height="${height - 1}" rx="12" fill="${t.surface}" stroke="${t.border}"/>
<g font-family='${FONT}'>
<text x="${PAD}" y="${PAD + 14}" font-size="17" font-weight="600" fill="${t.text}">${esc(title)}</text>
<text x="${PAD}" y="${PAD + 36}" font-size="13" fill="${t.muted}">${esc(subtitle)}</text>
${body}
</g>
</svg>
`;
}

function single(c, t) {
  const max = Math.max(...c.bars.map((b) => b.value));
  const top = PAD + 64;
  const row = 52;
  const h = 22;
  let body = "";
  c.bars.forEach((b, i) => {
    const y = top + i * row;
    const w = Math.max(2, ((X1 - X0) * b.value) / max);
    const last = i === c.bars.length - 1;
    body += `<text x="${X0 - 14}" y="${y + 9}" font-size="14" text-anchor="end" fill="${t.text}"${last ? ' font-weight="600"' : ""}>${esc(b.label)}</text>\n`;
    if (b.detail) body += `<text x="${X0 - 14}" y="${y + 26}" font-size="12" text-anchor="end" fill="${t.muted}">${esc(b.detail)}</text>\n`;
    body += bar(X0, y, w, h, last ? t.s1 : t.base) + "\n";
    body += `<text x="${X0 + w + 8}" y="${y + 16}" font-size="14" font-weight="600" fill="${t.text}">${fmt(b.value, c.decimals)} ${esc(c.unit)}</text>\n`;
  });
  body += `<line x1="${X0}" y1="${top - 8}" x2="${X0}" y2="${top + c.bars.length * row - 22}" stroke="${t.base}" stroke-width="1"/>\n`;
  const height = top + c.bars.length * row + PAD - 18;
  return frame(t, height, c.title, c.subtitle, body);
}

function grouped(c, t) {
  const max = Math.max(...c.groups.flatMap((g) => g.values));
  const colors = [t.s1, t.s2];
  const legendY = PAD + 62;
  let body = "";
  let lx = X0;
  c.series.forEach((s, i) => {
    body += `<rect x="${lx}" y="${legendY - 10}" width="12" height="12" rx="3" fill="${colors[i]}"/>`;
    body += `<text x="${lx + 18}" y="${legendY}" font-size="13" fill="${t.text}">${esc(s)}</text>\n`;
    lx += 18 + s.length * 7.4 + 24;
  });
  const top = legendY + 22;
  const h = 18;
  const gap = 2;
  const groupH = h * 2 + gap + 26;
  c.groups.forEach((g, gi) => {
    const y = top + gi * groupH;
    body += `<text x="${X0 - 14}" y="${y + h + 5}" font-size="14" text-anchor="end" fill="${t.text}">${esc(g.label)}</text>\n`;
    g.values.forEach((v, si) => {
      const yy = y + si * (h + gap);
      const w = Math.max(2, ((X1 - X0) * v) / max);
      body += bar(X0, yy, w, h, colors[si]) + "\n";
      body += `<text x="${X0 + w + 8}" y="${yy + 13}" font-size="13" fill="${t.text}">${fmt(v)}</text>\n`;
    });
  });
  body += `<line x1="${X0}" y1="${top - 6}" x2="${X0}" y2="${top + c.groups.length * groupH - 24}" stroke="${t.base}" stroke-width="1"/>\n`;
  const height = top + c.groups.length * groupH + PAD - 22;
  return frame(t, height, c.title, c.subtitle, body);
}

for (const [name, c] of Object.entries(data)) {
  for (const [mode, t] of Object.entries(THEMES)) {
    const svg = c.groups ? grouped(c, t) : single(c, t);
    writeFileSync(join(here, `${name.replace(/_/g, "-")}-${mode}.svg`), svg);
  }
}
console.log("charts written");
