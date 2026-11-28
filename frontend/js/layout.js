// Layout helpers for the designer's split between the canvas (top) and the properties panel (bottom).
// The panel's height is kept as a share of the workspace height, so it follows the window size.
export const SPLIT = { min: 0.15, max: 0.8, fallback: 0.4, step: 0.04, key: "dfx.designer.panelRatio" };

export const clampRatio = (r) => {
  const n = Number(r);
  if (!Number.isFinite(n)) return SPLIT.fallback;
  return Math.min(SPLIT.max, Math.max(SPLIT.min, n));
};

/** Panel share of the workspace for a pointer at `clientY`, given the workspace's rectangle. */
export const ratioFromPointer = (clientY, rect) => (rect && rect.height > 0 ? clampRatio((rect.top + rect.height - clientY) / rect.height) : SPLIT.fallback);

// Browser storage can be missing or blocked; the layout must work without it.
export function loadRatio() {
  try { const v = globalThis.localStorage && globalThis.localStorage.getItem(SPLIT.key); return v === null || v === undefined ? SPLIT.fallback : clampRatio(v); } catch { return SPLIT.fallback; }
}
export function saveRatio(r) {
  try { if (globalThis.localStorage) globalThis.localStorage.setItem(SPLIT.key, String(clampRatio(r))); } catch { /* not remembered */ }
}
