export const summarize = (m) => ({
  transformations: (m.definition.nodes || []).length,
  inputs: (m.definition.inputs || []).reduce((n, g) => n + g.ports.length, 0),
  outputs: (m.definition.outputs || []).reduce((n, g) => n + g.ports.length, 0),
});
export function copyName(name, taken) {
  const used = new Set(taken);
  let i = 1, next = `${name}_copy`;
  while (used.has(next)) next = `${name}_copy${++i}`;
  return next;
}
export const STARTER = {
  parameters: [],
  inputs: [{ id: "in", ports: [{ name: "IN_VALUE", type: "string" }] }],
  outputs: [{ id: "out", ports: [{ name: "OUT_VALUE", from: "IN_VALUE", type: "string" }] }],
  nodes: [],
  edges: [{ from: "in", to: "out" }],
};
