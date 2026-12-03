// Column delimiters for flat files. Mirrors engine/delimiters.py: a delimiter is stored as the CHARACTER ("|", "\t"), never as a name.
// The pure rules (no DOM) are tested on their own; delimiterInput() is the dropdown used by every file Source, Target and connection.
import { h } from "./ui.js";

/** [key, label, character]: the dropdown order. "custom" (any other single character) is added by delimiterInput. */
export const DELIMITER_PRESETS = [
  ["comma", "Comma ( , )", ","],
  ["pipe", "Pipe ( | )", "|"],
  ["tab", "Tab", "\t"],
  ["semicolon", "Semicolon ( ; )", ";"],
  ["colon", "Colon ( : )", ":"],
  ["caret", "Caret ( ^ )", "^"],
  ["tilde", "Tilde ( ~ )", "~"],
];
export const DEFAULT_DELIMITER = ",";
export const CUSTOM = "custom";

/** The preset key for a delimiter character, or "custom". An empty or missing delimiter is the default comma. */
export const delimiterKey = (value) => {
  const ch = value === undefined || value === null || value === "" ? DEFAULT_DELIMITER : value;
  const p = DELIMITER_PRESETS.find((x) => x[2] === ch);
  return p ? p[0] : CUSTOM;
};

const FORBIDDEN = { '"': "the double quote is the quoting character", "\n": "a line break ends a row", "\r": "a line break ends a row", "\0": "a NUL character is not allowed" };

/** A message when `value` cannot be used as a delimiter, else null. Same rules as the server. */
export function delimiterProblem(value) {
  const v = value === undefined || value === null || value === "" ? DEFAULT_DELIMITER : value;
  if (typeof v !== "string") return "The delimiter must be text.";
  if ([...v].length !== 1) return "The delimiter must be a single character.";
  if (FORBIDDEN[v]) return `${JSON.stringify(v)} cannot be a delimiter: ${FORBIDDEN[v]}.`;
  if (/^[\p{L}\p{N}]$/u.test(v)) return `${JSON.stringify(v)} cannot be a delimiter: letters and digits occur inside the data.`;
  return null;
}

/** A short, readable name for the summary line of a node ("comma", "tab", "custom “#”"). */
export function delimiterLabel(value) {
  const key = delimiterKey(value);
  if (key !== CUSTOM) return key;
  return `custom “${value}”`;
}

/**
 * The delimiter dropdown. `value` is the stored character, `onChange(char)` receives the new character.
 * Choosing "Custom…" shows a one-character box; a problem with the typed character is shown under it and is NOT passed on
 * (the previous valid value stays until a valid one is typed).
 */
export function delimiterInput(value, onChange, attrs = {}) {
  let key = delimiterKey(value);
  let custom = key === CUSTOM ? String(value) : "";
  const select = h("select", { value: key, "data-role": "delimiter-select", "aria-label": "Delimiter", ...attrs },
    [...DELIMITER_PRESETS.map(([k, label]) => h("option", { value: k }, label)), h("option", { value: CUSTOM }, "Custom…")]);
  const box = h("input", { type: "text", value: custom, maxlength: "1", placeholder: "one character", "data-role": "delimiter-custom", "aria-label": "Custom delimiter", hidden: key !== CUSTOM });
  const note = h("small", { class: "bad", "data-role": "delimiter-problem" });
  const showCustom = (on) => { if (on) box.removeAttribute("hidden"); else box.setAttribute("hidden", ""); };
  select.addEventListener("change", (e) => {
    key = e.target.value;
    note.textContent = "";
    if (key === CUSTOM) { showCustom(true); if (custom && !delimiterProblem(custom)) onChange(custom); return; }
    showCustom(false);
    onChange(DELIMITER_PRESETS.find((p) => p[0] === key)[2]);
  });
  box.addEventListener("input", (e) => {
    custom = e.target.value;
    const msg = custom === "" ? "Type the delimiter character." : delimiterProblem(custom);
    note.textContent = msg || "";
    if (!msg) onChange(custom);
  });
  return h("span", { class: "delimiter-input" }, select, box, note);
}
