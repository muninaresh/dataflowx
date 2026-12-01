// The SQL editor window for the Lookup override: write or change the SELECT that replaces the lookup table.
// Validate asks the engine (static checks first, then the database describes the query), so the messages are the real ones.
// Save is available once the CURRENT text has validated; an empty text means "no override" and can always be saved.
import { h, toast } from "./ui.js";
import { openModal } from "./modal.js";

/**
 * openSqlEditor({ title, intro, sql, validate, onSave })
 *   validate : async (sql) -> {ok, messages: [text], columns?: [names]}
 *   onSave   : (sql) => void   ("" clears the override)
 */
export function openSqlEditor({ title = "Lookup override", intro, sql = "", validate, onSave }) {
  let text = sql || "", result = null, busy = false;
  const fresh = () => (result && result.text === text.trim() ? result : null);
  const dirty = () => text !== (sql || "");

  const area = h("textarea", { class: "sqlarea", rows: 14, spellcheck: "false", "data-role": "sql-text", "aria-label": "Lookup override SQL", value: text,
    placeholder: "SELECT customer_id, customer_name, tier\nFROM public.customers\nWHERE active = true" });
  area.addEventListener("input", (e) => { text = e.target.value; update(); });
  area.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); runValidate(); } });
  const resultEl = h("div", { class: "exresult", "data-role": "sql-result", role: "status", "aria-live": "polite" });
  const validateBtn = h("button", { class: "btn", type: "button", "data-action": "sql-validate", on: { click: () => runValidate() } }, "Validate");
  const saveBtn = h("button", { class: "btn primary", type: "button", "data-action": "sql-save", on: { click: save } }, "Save");
  const cancelBtn = h("button", { class: "btn", type: "button", "data-action": "sql-cancel", on: { click: () => modal.close(false) } }, "Cancel");

  const modal = openModal({
    title, wide: true, label: title,
    onClose: () => !(dirty() && !window.confirm("Discard your changes to the SQL?")),
    body: h("div", { class: "sqlwin" },
      h("p", { class: "help" }, intro || "Write one SELECT statement. It replaces the lookup table: its columns become the lookup columns. It runs read-only, as a sub-select, once when the run starts."),
      area, resultEl),
    footer: [validateBtn, saveBtn, cancelBtn, h("small", { class: "help" }, "Leave it empty to read the table instead.")],
  });

  function update() {
    const r = fresh();
    const blank = text.trim() === "";
    resultEl.replaceChildren(...(busy ? [h("small", { class: "help" }, "Checking…")]
      : blank ? [h("small", { class: "help", "data-role": "sql-empty" }, "No override: the lookup reads the table. Save to clear it.")]
        : !r ? []
          : r.ok ? [h("p", { class: "good", "data-role": "sql-valid" }, `✓ The query is valid and returns ${r.columns ? r.columns.length : "some"} column(s).`),
            r.columns && r.columns.length ? h("div", { class: "chips", "data-role": "sql-columns" }, r.columns.map((c) => h("span", { class: "chip static" }, c))) : null].filter(Boolean)
            : [h("ul", { class: "errors", "data-role": "sql-errors" }, r.messages.map((m) => h("li", {}, m))), h("small", { class: "help" }, "The window stays open and your SQL is kept: correct it and click Validate again.")]));
    if ((r && r.ok && !busy) || (blank && !busy)) saveBtn.removeAttribute("disabled"); else saveBtn.setAttribute("disabled", "");
    if (busy) validateBtn.setAttribute("disabled", ""); else validateBtn.removeAttribute("disabled");
  }

  async function runValidate() {
    if (busy) return;
    if (text.trim() === "") { update(); return; }
    busy = true; update();
    let res;
    try { res = await validate(text); } catch (e) { res = { ok: false, messages: [`The SQL could not be checked: ${e.message}`] }; }
    busy = false;
    result = { ...res, messages: res.messages || [], text: text.trim() };
    update();
  }

  function save() {
    const blank = text.trim() === "", r = fresh();
    if (!blank && !(r && r.ok)) return;
    onSave(blank ? "" : text.trim());
    toast(blank ? "Lookup override cleared" : "Lookup override saved", "ok");
    modal.close(true);
  }

  update();
  return { modal, validate: runValidate };
}
