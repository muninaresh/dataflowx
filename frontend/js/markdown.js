// M44: the small part of Markdown that README.md and NOTES.md use, built as DOM nodes (never innerHTML).
import { h } from "./ui.js";

export const slug = (text) => String(text).toLowerCase().replace(/[`*_]/g, "").replace(/[^\p{L}\p{N}\s-]/gu, "").trim().replace(/\s/g, "-");

const INLINE = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\[[^\]]+\]\([^)\s]+\))/g;

function inline(text, jump) {
  const out = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    if (m[1]) out.push(h("code", {}, m[1].slice(1, -1)));
    else if (m[2]) out.push(h("strong", {}, inline(m[2].slice(2, -2), jump)));
    else {
      const [, label, href] = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(m[3]);
      if (/^https?:\/\//.test(href)) out.push(h("a", { href, target: "_blank", rel: "noopener noreferrer" }, label));
      // a section of a document: the address bar's # belongs to the router, so these scroll or switch instead
      else if (href.startsWith("#") || /^(README|NOTES)\.md(#|$)/.test(href)) out.push(h("button", { class: "linkish", type: "button", "data-doc-link": href, on: { click: () => jump(href) } }, label));
      else out.push(h("span", { title: href }, label));     // a file of the source tree: not served
    }
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

const cells = (line) => line.trim().replace(/^\||\|$/g, "").split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|"));
const BLOCK = /^(#{1,6}\s|```|\||\s*[-*]\s|\s*\d+\.\s| {4})/;

export function renderMarkdown(source, jump = () => {}) {
  const lines = source.replace(/\r/g, "").split("\n"), out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const head = /^(#{1,6})\s+(.*)$/.exec(line);
    if (!line.trim()) i += 1;
    else if (line.startsWith("```")) {
      const code = [];
      for (i += 1; i < lines.length && !lines[i].startsWith("```"); i += 1) code.push(lines[i]);
      i += 1;
      out.push(h("pre", {}, h("code", {}, code.join("\n"))));
    } else if (head) {
      out.push(h(`h${Math.min(6, head[1].length + 1)}`, { "data-anchor": slug(head[2]) }, inline(head[2], jump)));
      i += 1;
    } else if (line.startsWith("|") && /^\|?[\s:|-]+\|?$/.test(lines[i + 1] || "")) {
      const headers = cells(line), rows = [];
      for (i += 2; i < lines.length && lines[i].startsWith("|"); i += 1) rows.push(cells(lines[i]));
      out.push(h("div", { class: "tablewrap" }, h("table", { class: "grid" }, h("thead", {}, h("tr", {}, headers.map((c) => h("th", {}, inline(c, jump))))),
        h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", {}, inline(c, jump)))))))));
    } else if (/^\s*([-*]|\d+\.)\s/.test(line)) {
      const ordered = /^\s*\d+\./.test(line), items = [];
      while (i < lines.length && (/^\s*([-*]|\d+\.)\s/.test(lines[i]) || (/^\s{2,}\S/.test(lines[i]) && items.length))) {
        const item = /^\s*([-*]|\d+\.)\s+(.*)$/.exec(lines[i]);
        if (item) items.push(item[2]); else items[items.length - 1] += ` ${lines[i].trim()}`;
        i += 1;
      }
      out.push(h(ordered ? "ol" : "ul", {}, items.map((t) => h("li", {}, inline(t, jump)))));
    } else if (/^ {4}/.test(line)) {
      const code = [];
      for (; i < lines.length && /^ {4}/.test(lines[i]); i += 1) code.push(lines[i].slice(4));
      out.push(h("pre", {}, h("code", {}, code.join("\n"))));
    } else {
      const para = [line];
      for (i += 1; i < lines.length && lines[i].trim() && !BLOCK.test(lines[i]); i += 1) para.push(lines[i]);
      out.push(h("p", {}, inline(para.join(" "), jump)));
    }
  }
  return out;
}
