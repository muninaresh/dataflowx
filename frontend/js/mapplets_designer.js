// M50: Mapplets in the mapping designer (palette entries and instance properties). One input and one output group.
import { h } from "./ui.js";

/** Put a definition on a new instance, mapping nothing yet. The server re-reads the stored version on save. */
export function fillInstance(model, node, m) {
  const ref = `${m.name}@${m.version}`, d = m.definition, before = node.config?.inputs || {};
  model.base.mapplets = { ...(model.base.mapplets || {}), [ref]: d };
  node.config = { ref, params: node.config?.params || {}, groups: { in: d.inputs.map((g) => g.id), out: d.outputs.map((g) => g.id) },
    inputs: Object.fromEntries(d.inputs.map((g) => [g.id, Object.fromEntries(Object.entries(before[g.id] || {}).filter(([k]) => g.ports.some((p) => p.name === k)))])) };
  // a link to a group this version does not have would fail the run, so it is removed
  model.edges = model.edges.filter((e) => !(e.to === node.id && d.inputs.length > 1 && !node.config.groups.in.includes(e.toPort))
    && !(e.from === node.id && d.outputs.length > 1 && !node.config.groups.out.includes(e.fromPort)));
}
export function matchByName(ports, fields, map) {
  for (const p of ports) {
    const want = p.name.toLowerCase().replace(/^in_/, "");
    const hit = fields.find((f) => [p.name.toLowerCase(), want].includes(f.toLowerCase()));
    if (hit && !map[p.name]) map[p.name] = hit;
  }
}

export function mappletForm(node, ctx) {
  const c = node.config, d = ctx.mapplet && ctx.mapplet(c.ref);
  if (!d) return [h("p", { role: "alert" }, `The Mapplet ${c.ref || ""} is not available.`)];
  c.inputs = c.inputs || {}; c.params = c.params || {};
  const set = (bag, key, v) => { if (v) bag[key] = v; else delete bag[key]; ctx.touch(); };
  const version = h("select", { "data-role": "mapplet-version", "aria-label": "Mapplet version", on: { change: (e) => {
    const picked = versions.find((v) => String(v.version) === e.target.value);
    if (!picked) return;
    fillInstance(ctx.model(), node, { name: d.name, version: picked.version, definition: picked.definition });
    ctx.touch(); ctx.refreshPanel();
  } } }, h("option", { value: String(d.version) }, `Version ${d.version}`));
  let versions = [];
  ctx.mappletVersions?.(d.name).then((list) => {
    versions = list;
    for (const v of list) if (v.version !== d.version) version.appendChild(h("option", { value: String(v.version) }, `Version ${v.version}`));
  }).catch(() => {});
  return [
    h("p", {}, `${d.name}. ${d.description || ""}`), version,
    ...d.inputs.flatMap((group) => {
      const fields = ctx.fields(d.inputs.length > 1 ? group.id : "in") || [], map = (c.inputs[group.id] = c.inputs[group.id] || {});
      return [h("h4", {}, d.inputs.length > 1 ? `Input ports: ${group.id}` : "Input ports"),
        h("button", { class: "btn small", type: "button", on: { click: () => { matchByName(group.ports, fields, map); ctx.touch(); ctx.refreshPanel(); } } }, "Match by name"),
        ...group.ports.map((p) => h("label", { class: "field" }, `${p.name} (${p.type || "string"})${p.required ? " *" : ""}`,
          h("select", { "data-port-map": p.name, value: map[p.name] || "", on: { change: (e) => set(map, p.name, e.target.value) } },
            h("option", { value: "" }, "Not mapped"), [...new Set([...fields, map[p.name]].filter(Boolean))].map((f) => h("option", { value: f }, f)))))];
    }),
    ...d.outputs.flatMap((g) => [h("h4", {}, d.outputs.length > 1 ? `Output ports: ${g.id}` : "Output ports"),
      h("ul", {}, g.ports.map((p) => h("li", {}, `${p.name} (${p.type || "string"})`)))]),
    (d.parameters || []).length ? h("h4", {}, "Parameters") : null,
    ...(d.parameters || []).map((p) => h("label", { class: "field" }, p.name,
      h("input", { value: c.params[p.name] || "", placeholder: p.default ?? "", on: { input: (e) => set(c.params, p.name, e.target.value) } }))),
  ];
}
