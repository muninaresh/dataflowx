// Incoming datatypes for the designer (display only: the engine is not involved and nothing here is saved in the mapping).
// The engine reports field NAMES per node; the types are worked out here from what is declared, following the engine's own rules:
//   CSV source      the declared column types; every unlisted column is read as text (string)
//   PostgreSQL table  the table's column types (loaded from the connection); a SQL override has no known types
//   Filter, Sorter  pass every field through unchanged
//   Union           the types of the first input
//   Joiner          left fields keep their type; right fields keep theirs, also when renamed with the prefix or in the chosen output columns
//   Aggregator      group-by fields keep their type; count is integer; sum, smallest and largest keep the field's type; average is decimal (float for float)
//   Rank (M32)      every incoming field keeps its type, plus the rank field with the datatype chosen in the node
//   Remove Null Rows  passes every field through unchanged (on both outputs)
//   Deduplicate     keeps the types of the fields that leave it (all of them, or output_columns), on both outputs
//   Row Existence   the primary input's types for the fields that leave it; reference fields never leave
//   Data Validation   passes every field through; the validation columns (status, error count ...) are added on the INVALID output, and on the valid one only with valid_metadata or flag mode
//   Hash Key, Surrogate Key  pass every field through and add the new field: string or integer, as chosen
//   Flatten / Explode  the kept incoming fields keep their type; each included column has the datatype chosen (auto = unknown: the JSON value's own type); an index field is integer
//   Expression      pass-through ports keep their incoming type; a calculated output has its declared datatype, or none ("auto")
// A name whose type cannot be known is simply missing from the result: the UI shows "unknown".
import { outputColumns } from "./masking_logic.js";
import { outputColumns as normalizerColumns } from "./normalizer_logic.js";
import { outputNames as sequenceNames, outputType as sequenceType } from "./sequence_logic.js";
import { outputColumns as spColumns } from "./sp_logic.js";
import { upstreamsOf, getNode, validationColumns, validOutputHasColumns, flattenColumnName, concreteType } from "./model.js";

/** PostgreSQL data_type (information_schema) -> the engine's datatype names. */
export function pgToEngineType(dataType) {
  const t = String(dataType || "").toLowerCase();
  if (!t) return null;
  if (["integer", "bigint", "smallint", "int", "int2", "int4", "int8", "serial", "bigserial"].includes(t)) return "integer";
  if (["numeric", "decimal", "money"].includes(t)) return "decimal";
  if (["real", "double precision", "float", "float4", "float8"].includes(t)) return "float";
  if (t === "boolean" || t === "bool") return "boolean";
  if (t === "date") return "date";
  if (t.startsWith("timestamp")) return "timestamp";
  return "string";
}

/** MySQL DATA_TYPE (+ COLUMN_TYPE, to spot tinyint(1)) -> the engine's datatype names. Mirrors engine/connectors/mysql.py to_engine_type. */
export function mysqlToEngineType(dataType, columnType) {
  const t = String(dataType || "").toLowerCase(), ct = String(columnType || "").toLowerCase();
  if (!t) return null;
  if (t === "tinyint" && ct.startsWith("tinyint(1)")) return "boolean";
  if ([ "tinyint", "smallint", "mediumint", "int", "integer", "bigint", "year"].includes(t)) return "integer";
  if (["decimal", "numeric", "dec", "fixed"].includes(t)) return "decimal";
  if (["float", "double", "real", "double precision"].includes(t)) return "float";
  if (t === "date") return "date";
  if (t === "datetime" || t === "timestamp") return "timestamp";
  return "string";                                    // char, varchar, text, enum, set, json, time, bit, blobs ...
}

/** A column row from GET /connections/{id}/columns -> the engine datatype, by the kind of connection it came from. */
export const columnEngineType = (connType, col) => (connType === "mysql" ? mysqlToEngineType(col.data_type, col.column_type) : pgToEngineType(col.data_type));

/** Can these two datatypes be joined or compared? All number types can; an unknown type (null) is never reported. */
export const sameFamily = (a, b) => !a || !b || (["integer", "decimal", "float"].includes(a) ? "number" : a) === (["integer", "decimal", "float"].includes(b) ? "number" : b);

export const sourceKey = (config) => `${(config && config.connection) || ""}|${(config && config.object) || ""}`;

/** [[right field, the name it has next to the left fields]]: a right field whose name is already used (ignoring upper/lower case) gets the prefix. */
export function joinerRightNames(leftNames, rightNames, prefix) {
  const used = new Set(leftNames.map((n) => String(n).toLowerCase())), out = [];
  for (const r of rightNames) {
    const name = used.has(String(r).toLowerCase()) ? `${prefix}${r}` : r;
    used.add(String(name).toLowerCase());
    out.push([r, name]);
  }
  return out;
}

/**
 * Output types of one node: {fieldName: type}.
 * fields: {nodeId: [names] | null} from the engine's analysis; sourceCols: {"connection|schema.table": {column: type}}.
 */
export function nodeOutputTypes(model, nodeId, fields, sourceCols, memo = new Map(), busy = new Set()) {
  if (memo.has(nodeId)) return memo.get(nodeId);
  if (busy.has(nodeId)) return {};                                    // a cycle is reported elsewhere: never loop here
  busy.add(nodeId);
  const node = getNode(model, nodeId), out = {};
  const c = (node && node.config) || {};
  const names = (fields && fields[nodeId]) || null;
  const up = (port = "in") => {
    const link = upstreamsOf(model, nodeId).find((l) => l.port === port);
    return link ? linkTypes(model, link, fields, sourceCols, memo, busy) : {};
  };
  const keep = (from, list) => { for (const n of list) if (from[n]) out[n] = from[n]; };
  if (node) {
    switch (concreteType(model, node) || node.type) {          // a standard Source runs as the operator of its connection's type
      case "csv_source": {
        const schema = c.schema || {};
        for (const n of names || Object.keys(schema)) out[n] = schema[n] || "string";
        break;
      }
      case "pg_source": case "mysql_source": {
        const cols = (!c.query && sourceCols && sourceCols[sourceKey(c)]) || null;
        if (cols) for (const n of names || Object.keys(cols)) { const t = cols[n] || cols[String(n).toLowerCase()]; if (t) out[n] = t; }
        break;
      }
      case "filter": case "sorter": Object.assign(out, up()); break;
      case "union": Object.assign(out, up()); break;
      case "remove_null_rows": Object.assign(out, up()); break;
      case "deduplicate": case "row_existence": {
        const incoming = up(node.type === "row_existence" ? "primary" : "in");
        keep(incoming, names || (Array.isArray(c.output_columns) && c.output_columns.length ? c.output_columns : Object.keys(incoming)));
        break;
      }
      case "data_validation":
        Object.assign(out, up());
        if (validOutputHasColumns(c)) for (const col of validationColumns(c)) out[col.name] = col.type;
        break;
      case "masking": {                                         // M35: untouched columns keep their type; a masked column has its rule's type (null = decided by the data)
        const incoming = up();
        for (const o of outputColumns(Object.keys(incoming), incoming, c)) if (o.type) out[o.name] = o.type;
        break;
      }
      case "stored_procedure": {                                // M38: incoming types stay; OUT / INOUT / RETURN fields and result columns have the parameter / column type
        Object.assign(out, up());
        for (const col of spColumns([], {}, c, c.connection_type || "postgres")) if (col.kind !== "kept" && col.name) out[col.name] = col.type || "string";
        break;
      }
      case "sequence_generator": {                              // M37: incoming types stay; NEXTVAL / CURRVAL are integer (SMALLINT / INTEGER / BIGINT) or decimal
        Object.assign(out, up());
        const names = sequenceNames(c), t = sequenceType(c);
        if (names.nextval) out[names.nextval] = t;
        if (names.currval) out[names.currval] = t;
        break;
      }
      case "normalizer": {                                      // M36: kept fields keep their type; each output field has its group's datatype (when known)
        const incoming = up();
        for (const o of normalizerColumns(Object.keys(incoming), incoming, c)) if (o.type) out[o.name] = o.type;
        break;
      }
      case "transaction_control":                               // M34: nothing is added, nothing is removed
        Object.assign(out, up());
        break;
      case "rank":                                              // M32: the incoming types, plus the rank column with its chosen datatype
        Object.assign(out, up());
        if (c.output) out[c.output] = ["integer", "decimal", "float", "string"].includes(c.type) ? c.type : "integer";
        break;
      case "web_service": {                                     // M33: incoming types stay; response columns have the datatype chosen for them ("auto" is not known)
        const kept = Array.isArray(c.keep_fields) ? c.keep_fields : Object.keys(up());
        const incoming = up();
        for (const n of kept) if (incoming[n]) out[n] = incoming[n];
        for (const col of (c.response && c.response.columns) || []) if (col && col.name && col.include !== false && col.type && col.type !== "auto") out[col.name] = col.type;
        if (c.status_field) out[c.status_field] = "integer";
        if (c.error_field) out[c.error_field] = "string";
        break;
      }
      case "hash_key": case "surrogate_key":
        Object.assign(out, up());
        if (c.output) out[c.output] = c.type === "string" || c.type === "integer" ? c.type : (node.type === "hash_key" ? "string" : "integer");
        break;
      case "pivot": {
        const incoming = up(), fn = c.function || "sum", vt = incoming[c.value];
        keep(incoming, c.group_by || []);
        const t = fn === "count" || fn === "count_all" ? "integer" : fn === "avg" ? (vt === "float" ? "float" : "decimal") : vt;
        const cols = names ? names.filter((n) => !(c.group_by || []).includes(n)) : [];
        for (const n of cols) out[n] = n === c.other_column ? (t || undefined) : t;
        for (const n of Object.keys(out)) if (!out[n]) delete out[n];
        break;
      }
      case "unpivot": {
        const incoming = up(), moved = c.columns || [];
        const kept = c.id_columns && c.id_columns.length ? c.id_columns : Object.keys(incoming).filter((n) => !moved.includes(n));
        keep(incoming, kept);
        out[c.name_column || "ATTRIBUTE"] = "string";
        const kinds = [...new Set(moved.map((m) => incoming[m]).filter(Boolean))];
        const vt = c.value_type && c.value_type !== "auto" ? c.value_type : kinds.length === 1 ? kinds[0] : null;
        if (vt) out[c.value_column || "VALUE"] = vt;
        break;
      }
      case "flatten": {
        const incoming = up();
        const keepList = Array.isArray(c.keep_fields) ? c.keep_fields : Object.keys(incoming);
        keep(incoming, keepList);
        for (const col of c.columns || []) {
          if (!col || !col.path || col.include === false) continue;
          if (col.type && col.type !== "auto") out[flattenColumnName(c, col)] = col.type;
        }
        for (const a of c.explode || []) if (a && a.index_field) out[a.index_field] = "integer";
        break;
      }
      case "joiner": {
        const left = up("left"), right = up("right");
        if (Array.isArray(c.output_columns)) {                           // chosen output columns: only these leave the node, under their output names
          for (const o of c.output_columns) {
            if (!o || o.include === false || !o.name) continue;
            const t = (o.side === "right" ? right : left)[o.name];
            if (t) out[o.output || o.name] = t;
          }
          break;
        }
        const scope = joinerRightNames(Object.keys(left), Object.keys(right), c.right_prefix ?? "right_");
        for (const n of Object.keys(left)) out[n] = left[n];
        for (const [r, name] of scope) if (right[r]) out[name] = right[r];
        break;
      }
      case "aggregator": {
        const incoming = up();
        keep(incoming, c.group_by || []);
        for (const a of c.aggregates || []) {
          if (!a || !a.name) continue;
          const src = incoming[a.field];
          if (a.function === "count" || a.function === "count_all") out[a.name] = "integer";
          else if (a.function === "avg") out[a.name] = src === "float" ? "float" : "decimal";
          else if (src) out[a.name] = src;                              // sum, smallest, largest
        }
        break;
      }
      case "expression": {
        const incoming = up();
        if (Array.isArray(c.ports)) {
          for (const p of c.ports) {
            if (!p || !p.name || !p.output) continue;
            if (p.input) { if (incoming[p.name]) out[p.name] = incoming[p.name]; } else if (p.type) out[p.name] = p.type;
          }
        } else {                                                        // the older layout: everything passes through, the listed outputs are added
          Object.assign(out, incoming);
          for (const o of c.outputs || []) if (o && o.name && o.type) out[o.name] = o.type;
        }
        break;
      }
      default: break;
    }
  }
  busy.delete(nodeId);
  memo.set(nodeId, out);
  return out;
}

/** Types of the fields that arrive through one link {from, fromPort}: the upstream node's output types, plus the validation columns when the link leaves a Data Validation node's "invalid" output. */
export function linkTypes(model, link, fields, sourceCols, memo = new Map(), busy = new Set()) {
  const types = nodeOutputTypes(model, link.from, fields, sourceCols, memo, busy);
  const from = getNode(model, link.from);
  if (from && from.type === "data_validation" && link.fromPort === "invalid" && !validOutputHasColumns(from.config)) {
    const out = { ...types };
    for (const col of validationColumns(from.config)) out[col.name] = col.type;
    return out;
  }
  return types;
}

/** Types of the fields arriving at one named input of a node (Row Existence has "primary" and "reference"). */
export function portTypes(model, nodeId, port, fields, sourceCols) {
  const link = upstreamsOf(model, nodeId).find((l) => l.port === port);
  return link ? linkTypes(model, link, fields, sourceCols) : {};      // through the link, so the extra columns of a Data Validation "invalid" output are seen
}

const FAMILY = { integer: "number", decimal: "number", float: "number", string: "text", boolean: "boolean", date: "date", timestamp: "timestamp" };
const FAMILY_NAME = { number: "a number", text: "text", boolean: "a boolean", date: "a date", timestamp: "a timestamp" };

/** Row Existence: the match conditions whose two fields have datatypes that can never match (a number against text, a date against a
 *  timestamp ...). Only fields whose type is known are judged; an unknown type is never a problem. Returns messages. */
export function matchProblems(model, nodeId, fields, sourceCols) {
  const node = getNode(model, nodeId);
  if (!node || node.type !== "row_existence") return [];
  const primary = portTypes(model, nodeId, "primary", fields, sourceCols), reference = portTypes(model, nodeId, "reference", fields, sourceCols);
  const out = [];
  for (const cond of (node.config && node.config.conditions) || []) {
    if (!cond || !cond.primary || !cond.reference) continue;
    const a = primary[cond.primary], b = reference[cond.reference];
    if (!a || !b || FAMILY[a] === FAMILY[b]) continue;
    out.push(`${cond.primary} is ${FAMILY_NAME[FAMILY[a]] || a} (${a}) but ${cond.reference} is ${FAMILY_NAME[FAMILY[b]] || b} (${b}): they can never match. Convert one of them in an Expression node first.`);
  }
  return out;
}

/** Types of the fields arriving at one input of a node ("in" unless it is a Joiner's "left" or "right"). */
export function incomingTypes(model, nodeId, fields, sourceCols, port = "in") {
  const link = upstreamsOf(model, nodeId).find((l) => l.port === port);
  return link ? linkTypes(model, link, fields, sourceCols) : {};
}

/** Every PostgreSQL or MySQL table source above a node (so the designer knows which table columns to load). */
export function upstreamPgSources(model, nodeId, seen = new Set()) {
  if (seen.has(nodeId)) return [];
  seen.add(nodeId);
  const found = [];
  const node = getNode(model, nodeId);
  const ct = node && concreteType(model, node);
  if (node && (ct === "pg_source" || ct === "mysql_source") && !(node.config || {}).query) found.push(node);
  for (const l of upstreamsOf(model, nodeId)) found.push(...upstreamPgSources(model, l.from, seen));
  return found;
}
