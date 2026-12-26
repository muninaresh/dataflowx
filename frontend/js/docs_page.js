// M44: Documentation: README.md and NOTES.md as the server has them now (see backend/app/routes_docs.py).
import { h, mount } from "./ui.js";
import { get } from "./api.js";
import { pageHeader, tabBar, errorState } from "./components.js";
import { renderMarkdown } from "./markdown.js";

export async function docsPage(root, [name]) {
  let current = name === "notes" ? "notes" : "readme";
  const tabs = h("div", {}), body = h("article", { class: "card docview", "data-role": "doc-body", tabindex: "0" });
  const scrollTo = (anchor) => {
    const target = anchor && [...body.childNodes].find((n) => n.getAttribute && n.getAttribute("data-anchor") === anchor);
    if (target && target.scrollIntoView) target.scrollIntoView({ block: "start" });
  };
  const jump = async (href) => {
    const [file, anchor] = href.split("#");
    const want = file === "NOTES.md" ? "notes" : file === "README.md" ? "readme" : current;
    if (want !== current) await show(want);
    scrollTo(anchor);
  };
  async function show(key) {
    current = key;
    mount(tabs, tabBar([["readme", "README"], ["notes", "Release notes"]], current, (k) => show(k)));
    mount(body, h("p", { class: "help" }, "Loading…"));
    try {
      const doc = await get(`/documentation/${key}`);
      if (current === key) mount(body, renderMarkdown(doc.text, jump));
    } catch (e) { mount(body, errorState(`Could not load the document: ${e.message}`)); }
  }
  mount(root, h("div", { class: "content" }, pageHeader({ title: "Documentation", description: "Shown directly from README.md and NOTES.md." }), tabs, body));
  await show(current);
}
