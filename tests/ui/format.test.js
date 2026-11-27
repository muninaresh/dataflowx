import test from "node:test";
import assert from "node:assert/strict";
import { fmtDuration, fmtTime } from "../../frontend/js/ui.js";

test("durations read naturally", () => {
  const at = (ms) => fmtDuration("2026-01-01T10:00:00", new Date(new Date("2026-01-01T10:00:00").getTime() + ms).toISOString().replace("Z", ""));
  assert.equal(fmtDuration("2026-01-01T10:00:00", "2026-01-01T10:00:00"), "0 ms");
  assert.equal(fmtDuration("2026-01-01T10:00:00.000", "2026-01-01T10:00:00.250"), "250 ms");
  assert.equal(fmtDuration("2026-01-01T10:00:00", "2026-01-01T10:00:01.500"), "1.5 s");
  assert.equal(fmtDuration("2026-01-01T10:00:00", "2026-01-01T10:01:15"), "1 min 15 s");
  assert.equal(fmtDuration("2026-01-01T10:00:00", "2026-01-01T11:01:40"), "1 h 1 min");
  assert.equal(fmtDuration("2026-01-01T10:00:00", null), "");        // still running
  assert.equal(fmtDuration(null, "2026-01-01T10:00:00"), "");
  assert.equal(fmtDuration("2026-01-01T10:00:05", "2026-01-01T10:00:00"), "");   // never negative
  assert.equal(typeof at(5), "string");
});

test("times with a zone are shown in the viewer's own time zone; others are shown as they are", () => {
  assert.equal(fmtTime("2026-01-01T10:00:12"), "2026-01-01 10:00:12");
  assert.equal(fmtTime(""), ""); assert.equal(fmtTime(null), "");
  const d = new Date("2026-11-22T11:46:20+00:00"), p = (n) => String(n).padStart(2, "0");
  const local = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  assert.equal(fmtTime("2026-11-22T11:46:20+00:00"), local);
  assert.equal(fmtTime("2026-11-22T11:46:20Z"), local);
  assert.equal(fmtTime("2026-11-22T17:16:20+05:30"), local);          // the same moment written with another offset
});
