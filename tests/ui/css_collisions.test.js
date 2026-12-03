// Guards against two class-name collisions that made form controls huge (a 320px-tall column drop-down in every form row).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
const css = ["app.css", "theme.css"].map((f) => readFileSync(new URL(`../../frontend/css/${f}`, import.meta.url), "utf8")).join("\n").replace(/\/\*[\s\S]*?\*\//g, "");
const js = (f) => readFileSync(new URL(`../../frontend/js/${f}`, import.meta.url), "utf8");
const rulesFor = (sel) => [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter((m) => m[1].split(",").some((s) => s.trim() === sel)).map((m) => m[2]);

test(".picker (the inline field chooser inside form rows) has no minimum height or column layout", () => {
  for (const body of rulesFor(".picker")) { assert.doesNotMatch(body, /min-height/); assert.doesNotMatch(body, /flex-direction\s*:\s*column/); }
});

test("the file / table selection window uses .filepicker, so it cannot affect the inline choosers", () => {
  assert.match(js("endpoint_ui.js"), /class: "filepicker"/);
  assert.doesNotMatch(js("endpoint_ui.js"), /class: "picker"/);
  assert.ok(rulesFor(".filepicker").some((b) => /min-height/.test(b)));
});

test(".empty as a state modifier (button.exprprev.empty, dd.empty) does not inherit the empty-state card padding", () => {
  assert.equal(rulesFor(".empty").length, 0, "the empty-state card rule must be div.empty");
  assert.ok(rulesFor("div.empty").some((b) => /padding/.test(b)));
});
