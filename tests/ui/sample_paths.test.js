// The starter templates use the same folders as the shipped samples: inputs in source_files/, outputs in target_files/.
import test from "node:test";
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { TEMPLATES } from "../../frontend/js/templates.js";

const samples = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "samples");

function filePaths(spec) {
  const out = [];
  if (spec.settings && spec.settings.rejects_path) out.push(["target", spec.settings.rejects_path]);
  for (const n of spec.nodes || []) {
    const c = n.config || {};
    if (n.type === "csv_source") out.push(["source", c.path]);
    else if (n.type === "csv_target") out.push(["target", c.path]);
    else if (n.type === "lookup" && c.source && c.source.type === "csv") out.push(["source", c.source.path]);
  }
  return out;
}

test("every starter template reads from source_files/ and writes to target_files/, and its input files exist", () => {
  let checked = 0;
  for (const [key, t] of Object.entries(TEMPLATES)) {
    for (const [kind, p] of filePaths(t.spec)) {
      assert.ok(p.startsWith(kind === "source" ? "source_files/" : "target_files/"), `${key}: ${p}`);
      if (kind === "source") assert.ok(existsSync(path.join(samples, p)), `${key}: ${p} is missing in samples/`);
      checked++;
    }
  }
  assert.ok(checked > 10);
});
