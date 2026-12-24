// Deleting mappings, sessions, folders and projects: one confirmation window for all of them.
// It first asks the server what depends on the item (so a blocked delete explains why, before anything is attempted),
// then offers Delete only when nothing blocks it. The server checks permission and dependencies again when the delete is sent.
import { h, toast } from "./ui.js";
import { get, del, ApiError } from "./api.js";
import { openModal } from "./modal.js";

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** What the window says: { blockers: [text], keeps: [text] }. Pure, so it is tested on its own. */
export function describeDependencies(noun, dep) {
  const d = dep || {};
  const blockers = Array.isArray(d.blockers) ? d.blockers.slice() : [];
  const keeps = [];
  if (noun === "mapping") {
    if (d.runs) keeps.push(`the run history (${plural(d.runs, "run")}) stays visible under Run history`);
    if (d.versions) keeps.push(`its ${plural(d.versions, "published version")} and ${plural(d.revisions || 0, "revision")} are kept, because past runs point at them`);
  }
  if (noun === "session" || noun === "workflow") keeps.push("its run history is kept");
  return { blockers, keeps };
}

/**
 * Opens the confirmation window.
 *   noun: "mapping" | "session" | "folder" | "project"     name: what the user called it
 *   typeName: true asks the user to type the name before Delete is enabled (used for a project: the biggest thing that can be deleted)
 *   dependenciesPath: GET path that returns { blockers: [...], ... }  (omit for a session: nothing can block it)
 *   deletePath: DELETE path       onDeleted(): called after the server accepted the delete
 * Returns the modal (tests drive it through the data-action hooks).
 */
export function confirmDelete({ noun, name, dependenciesPath, deletePath, onDeleted, typeName = noun === "project" }) {
  const status = h("div", { "data-role": "delete-status" }, h("p", { class: "help" }, "Checking what depends on it…"));
  const confirm = h("button", { class: "btn danger", type: "button", "data-action": "confirm-delete", disabled: true }, `Delete ${noun}`);
  // The type-the-name guard: Delete stays off until nothing blocks the delete AND the exact name was typed.
  let blocked = true, sending = false;
  const typed = typeName ? h("input", { type: "text", class: "delete-typed", "data-role": "delete-typed", autocomplete: "off", spellcheck: "false", "aria-label": `Type the ${noun} name to confirm`, placeholder: name }) : null;
  const typedOk = () => !typed || typed.value.trim() === String(name);
  const refresh = () => { if (blocked || sending || !typedOk()) confirm.setAttribute("disabled", ""); else confirm.removeAttribute("disabled"); };
  if (typed) typed.addEventListener("input", refresh);
  const cancel = h("button", { class: "btn", type: "button", "data-action": "cancel-delete" }, "Cancel");
  const modal = openModal({ title: `Delete ${noun} “${name}”?`, body: status, footer: [cancel, confirm], label: `Delete ${noun}` });
  cancel.addEventListener("click", () => modal.close(true));

  const show = (dep) => {
    const { blockers, keeps } = describeDependencies(noun, dep);
    const parts = [];
    if (blockers.length) {
      parts.push(h("p", { class: "bad", "data-role": "delete-blocked" }, `This ${noun} cannot be deleted yet:`),
        h("ul", { "data-role": "delete-blockers" }, blockers.map((b) => h("li", {}, b))));
    } else {
      parts.push(h("p", {}, `This permanently deletes the ${noun}${noun === "folder" || noun === "project" ? " (it is empty)" : ""}. It cannot be undone.`));
      if (keeps.length) parts.push(h("ul", { "data-role": "delete-keeps" }, keeps.map((k) => h("li", {}, k.charAt(0).toUpperCase() + k.slice(1) + "."))));
    }
    if (typed && !blockers.length) parts.push(h("label", { class: "delete-typedbox" }, h("span", {}, `To confirm, type the ${noun} name `, h("strong", {}, name), ":"), typed));
    status.replaceChildren(...parts);
    blocked = blockers.length > 0; refresh();
  };

  const failed = (e) => {
    status.replaceChildren(h("p", { class: "bad", "data-role": "delete-error" }, e instanceof ApiError ? e.message : `Unexpected error: ${e.message}`));
    blocked = true; refresh();
  };

  (dependenciesPath ? get(dependenciesPath) : Promise.resolve({})).then(show, failed);

  confirm.addEventListener("click", async () => {
    if (confirm.hasAttribute("disabled")) return;     // still checking, blocked, name not typed, or already sending
    sending = true; refresh(); cancel.setAttribute("disabled", "");
    try {
      await del(deletePath);
    } catch (e) {
      sending = false; cancel.removeAttribute("disabled");
      failed(e);                      // for example a session was created a moment ago: the server's message says why
      return;
    }
    modal.close(true);
    toast(`Deleted ${noun} “${name}”`, "ok");
    if (onDeleted) onDeleted();
  });
  return modal;
}
