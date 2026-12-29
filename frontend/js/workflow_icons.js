// M43: the look of every workflow component, in ONE place (the workflow counterpart of node_icons.js).
// Used by the palette, the canvas, the properties header and the published-version view. Presentation only:
// nothing here is saved in a workflow or read by the engine. 24x24 stroke glyphs; a component type never changes.
// The "icon" field of GET /workflow-components is kept for older clients; this registry is what the screens draw.
import { h, s } from "./ui.js";

export const CATEGORY_COLORS = { lifecycle: "#16A34A", routing: "#B45309", parallel: "#7C3AED", looping: "#0F766E", control: "#2563EB", errors: "#DC2626", activities: "#475569", files: "#0E7C66" };

/** type -> [colour, path] */
export const WORKFLOW_ICONS = {
  // a play triangle inside a ring
  start: ["#16A34A", "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM10 8l6 4-6 4z"],
  // a finish flag
  end: ["#166534", "M5 21V4M5 4h13l-2.5 4.5L18 13H5M10 4v9M5 8.5h10.5"],
  // a diamond that asks a question and leaves two ways
  decision: ["#B45309", "M9 4l6 8-6 8-6-8zM15 12h2M17 12V6h4M17 12v6h4"],
  // one input fanned out to three labelled outputs
  switch: ["#D97706", "M3 12h6M9 12l6-7h6M9 12h12M9 12l6 7h6M9 12h.01"],
  // a fork bar with three parallel lanes
  parallel: ["#7C3AED", "M3 12h4M7 4v16M7 5h10M7 12h10M7 19h10M19 4v2M19 11v2M19 18v2"],
  // three lanes meeting in one
  merge: ["#6D28D9", "M3 5h4l6 7M3 12h10M3 19h4l6-7M13 12h8M18 9l3 3-3 3"],
  // an hourglass
  wait: ["#2563EB", "M6 3h12M6 21h12M7 3c0 5 5 6 5 9s-5 4-5 9M17 3c0 5-5 6-5 9s5 4 5 9M9.5 18.5h5"],
  // an arc that leaps over a step
  jump: ["#1D4ED8", "M4 17C5 6 17 4 19 13M15.5 11l3.5 3 2-4.5M3 21h3M10 21h4M18 21h3"],
  // a stop octagon
  terminate: ["#B91C1C", "M8 3h8l5 5v8l-5 5H8l-5-5V8zM9 9h6v6H9z"],
  // a stack of items with a return arrow
  for_each: ["#0F766E", "M3 4h7v4H3zM3 10h7v4H3zM3 16h7v4H3zM14 6h2a5 5 0 0 1 0 12h-2M16.5 15.5L14 18l2.5 2.5"],
  // a loop with its condition diamond at the top (checked first)
  while: ["#0D9488", "M12 2l3.5 3.5L12 9 8.5 5.5zM15.5 5.5H18a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7.5a2 2 0 0 1 2-2h2.5M14.5 16.5L12 19l2.5 2.5"],
  // the same loop with its condition diamond at the bottom (checked after)
  until: ["#115E59", "M12 15l3.5 3.5L12 22l-3.5-3.5zM8.5 18.5H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v9.5a2 2 0 0 1-2 2h-2.5M9.5 2.5L12 5 9.5 7.5"],
  // an arrow leaving a broken ring
  break: ["#C2410C", "M13 5.5A8 8 0 1 0 13 18.5M10 12h11M17 8l4 4-4 4"],
  // skip forward
  continue: ["#0E7490", "M4 5l8 7-8 7zM12 5l8 7-8 7zM21 5v14"],
  // an error burst
  throw_error: ["#DC2626", "M12 2l2.5 5 5-2-2 5 5 2.5-5 2 2 5.5-5-2.5L12 22l-2.5-5-5 2 2-5-4.5-2 5-2.5-2-5 5 2zM12 9v4M12 16h.01"],
  // a shield holding a caught arrow
  catch: ["#9F1239", "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM12 7v8M8.5 11.5L12 15l3.5-3.5"],
  // a variable box with an equals sign
  set_variable: ["#475569", "M8 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h3M16 3h3a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-3M8 9.5h8M8 14.5h8"],
  // connected data nodes: a mapping pipeline that is run
  run_session: ["#0369A1", "M3 4h6v5H3zM3 15h6v5H3zM15 9.5h6v5h-6zM9 6.5h2.5a1 1 0 0 1 1 1V11a1 1 0 0 0 1 1H15M9 17.5h2.5a1 1 0 0 0 1-1V13"],
  // a terminal window with a prompt
  shell_task: ["#334155", "M3 4h18v16H3zM6.5 9l3.5 3-3.5 3M12 15h5"],
  // code brackets around a slash
  python_task: ["#1D6FA5", "M8 7l-5 5 5 5M16 7l5 5-5 5M13.5 5l-3 14"],
  // a folder watched by an eye
  file_watcher: ["#0E7C66", "M3 9V5h6l2 2h10v3M5 17c2-3.5 4.5-5 7-5s5 1.5 7 5c-2 3.5-4.5 5-7 5s-5-1.5-7-5zM12 15.5a1.5 1.5 0 1 0 .01 0z"],
  // a page with a clock
  wait_for_file: ["#2F6F9F", "M13 3H5v18h7M13 3l4 4v3M13 3v4h4M17 13a4.5 4.5 0 1 0 .01 0zM17 15.5v2.2l1.6 1"],
  // a page with a magnifier and a question of yes or no
  file_exists: ["#7A5C00", "M12 21H5V3h8l4 4v3M13 3v4h4M14.5 13a3.5 3.5 0 1 0 .01 0zM17 19l4 3M13 16.5l1.2 1.2 2.3-2.4"],
  // a workflow window containing a smaller workflow
  call_workflow: ["#4F46E5", "M3 3h18v18H3zM3 7.5h18M6 11h4v3H6zM14 15h4v3h-4zM10 12.5h6V15"],
};

/** [colour, path] for a component type; a type added later still gets its category colour and a neutral box. */
export const workflowLook = (type, category) => WORKFLOW_ICONS[type] || [CATEGORY_COLORS[category] || "#475569", "M4 4h16v16H4z"];

/** An inline SVG of the component's glyph, `size` pixels square, in the component's colour. */
export function workflowIcon(type, { size = 30, category, className = "" } = {}) {
  const [color, d] = workflowLook(type, category);
  const box = h("span", { class: `wf-icon ${className}`.trim(), "data-wf-icon": type, "aria-hidden": "true" },
    s("svg", { viewBox: "0 0 24 24", width: size, height: size, fill: "none", stroke: color, "stroke-width": 1.7, "stroke-linecap": "round", "stroke-linejoin": "round", focusable: "false" }, s("path", { d })));
  // set through the style object: the page's Content-Security-Policy refuses style="" attributes
  if (box.style && box.style.setProperty) box.style.setProperty("--nc", color);
  return box;
}
