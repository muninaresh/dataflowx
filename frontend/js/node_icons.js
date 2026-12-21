// M27: the look of every transformation (colour + dedicated icon), in ONE place.
// Used by the palette (left pane), the canvas nodes, the properties header and the Data Preview header, so a transformation
// looks the same everywhere. Presentation only: nothing here is saved in a mapping or read by the engine.
// The glyphs themselves are drawn in components.js (ICONS); no icon library is used.
import { h } from "./ui.js";
import { icon } from "./components.js";

/** type -> [colour, icon name]. One icon per transformation; the three groups keep a sensible fallback for types added later. */
export const NODE_LOOK = {
  source: ["#0891B2", "database"], target: ["#2563EB", "target"],
  aggregator: ["#0EA5E9", "sigma"], data_validation: ["#DC6B19", "shieldCheck"], deduplicate: ["#0D9488", "copy"], expression: ["#F59E0B", "fx"],
  filter: ["#7C3AED", "filter"], flatten: ["#D946EF", "braces"], hash_key: ["#6366F1", "hash"], joiner: ["#16A34A", "join"], lookup: ["#F97316", "book"], masking: ["#DB2777", "mask"], normalizer: ["#0891B2", "normalize"],
  pivot: ["#A855F7", "pivot"], rank: ["#E11D48", "rank"], transaction_control: ["#CA8A04", "txn"], remove_null_rows: ["#0D9488", "emptySet"], router: ["#EC4899", "split"], row_existence: ["#0D9488", "searchCheck"],
  sequence_generator: ["#0F766E", "sequence"], sorter: ["#64748B", "sort"], stored_procedure: ["#7C3AED", "storedproc"], sql_transform: ["#B45309", "sqlTerminal"], surrogate_key: ["#6366F1", "key"], union: ["#14B8A6", "union"], unpivot: ["#A855F7", "unpivot"], web_service: ["#0E7490", "webService"], window: ["#8B5CF6", "appWindow"],
  // Older nodes that still open in saved mappings look like the standard Source / Target they convert to.
  csv_source: ["#0891B2", "database"], pg_source: ["#0891B2", "database"], mysql_source: ["#0891B2", "database"],
  csv_target: ["#2563EB", "target"], pg_target: ["#2563EB", "target"], mysql_target: ["#2563EB", "target"],
};
const GROUP_LOOK = { Sources: ["#0891B2", "database"], Transformations: ["#3B82F6", "flow"], Targets: ["#2563EB", "target"] };

/** [colour, icon name] for a node type; `info` (the NODE_TYPES entry) supplies the group fallback. */
export const lookOf = (type, info = {}) => NODE_LOOK[type] || GROUP_LOOK[info.group] || ["#3B82F6", "flow"];

/**
 * The small tinted icon shown before a transformation's name (HTML contexts: palette, panel headers).
 * nodeIcon("filter") / nodeIcon("filter", { size: 16, info }) -> <span class="nodeicon"> with the glyph inside.
 */
export function nodeIcon(type, { info, size = 16, className = "" } = {}) {
  const [color, name] = lookOf(type, info);
  return h("span", { class: `nodeicon ${className}`.trim(), "data-icon": name, "data-node-type": type, style: `--nc:${color}`, "aria-hidden": "true" }, icon(name, size));
}
