// Selection logic for the batch view (pure functions, no React), so it can be
// tested on its own: frontend/tests/selection.test.ts, run by pytest through
// Node's built-in test runner (backend/tests/test_frontend_logic.py).
//
// Rows are identified by their index (playlist position, from 1).

export interface SelectableRow {
  index: number;
  title: string;
  duration: number | null;
  selectable: boolean;
  archived: boolean;
}

export interface Filter {
  text: string; // title contains (case-insensitive); several words must all match
  maxSeconds: number | null; // "under 2 min" = 120
  minSeconds: number | null;
  hideArchived: boolean;
}

export const NO_FILTER: Filter = { text: "", maxSeconds: null, minSeconds: null, hideArchived: false };

export type RangeResult = { ok: true; indices: number[] } | { ok: false; error: string };

/**
 * "1-5, 8, 12-20" -> [1,2,3,4,5,8,12,...,20] (sorted, no duplicates).
 * Accepts commas, semicolons or spaces between parts, and "-", "–" or ".." in ranges.
 * "12-" means "12 to the end", "-5" means "1 to 5". Every number must be within 1..max.
 */
export function parseRanges(text: string, max: number): RangeResult {
  // "1 - 3" is one range: join the spaces around dashes first.
  const parts = text.replace(/\s*(-|–|\.\.)\s*/g, "$1").split(/[,;\s]+/).map((p) => p.trim()).filter(Boolean);
  if (parts.length === 0) return { ok: false, error: "Type item numbers, like 1-5, 8, 12-20." };
  if (max < 1) return { ok: false, error: "The list is empty." };
  const out = new Set<number>();
  for (const part of parts) {
    const m = /^(\d*)(?:-|–|\.\.)(\d*)$/.exec(part);
    let a: number;
    let b: number;
    if (/^\d+$/.test(part)) {
      a = b = parseInt(part, 10);
    } else if (m && (m[1] || m[2])) {
      a = m[1] ? parseInt(m[1], 10) : 1;
      b = m[2] ? parseInt(m[2], 10) : max;
    } else {
      return { ok: false, error: `"${part}" isn't a number or a range like 3-7.` };
    }
    if (a < 1 || b < 1) return { ok: false, error: "Item numbers start at 1." };
    if (a > max || b > max) return { ok: false, error: `There ${max === 1 ? "is only 1 item" : `are only ${max} items`} (you typed ${Math.max(a, b)}).` };
    if (a > b) return { ok: false, error: `"${part}" goes backwards; write ${b}-${a}.` };
    if (b - a > 100_000) return { ok: false, error: "That range is too big." };
    for (let i = a; i <= b; i++) out.add(i);
  }
  return { ok: true, indices: [...out].sort((x, y) => x - y) };
}

/** Does a row pass the filter? (Rows that fail are hidden, not unticked.) */
export function matches(row: SelectableRow, f: Filter): boolean {
  if (f.hideArchived && row.archived) return false;
  if (f.maxSeconds != null && (row.duration == null || row.duration >= f.maxSeconds)) return false;
  if (f.minSeconds != null && (row.duration == null || row.duration < f.minSeconds)) return false;
  const words = f.text.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length) {
    const title = row.title.toLowerCase();
    if (!words.every((w) => title.includes(w))) return false;
  }
  return true;
}

export function visibleRows<T extends SelectableRow>(rows: T[], f: Filter): T[] {
  return rows.filter((r) => matches(r, f));
}

/** Select all / none / invert act on the rows you can see (and can select). */
export function selectAll(sel: Set<number>, visible: SelectableRow[]): Set<number> {
  const next = new Set(sel);
  for (const r of visible) if (r.selectable) next.add(r.index);
  return next;
}

export function selectNone(sel: Set<number>, visible: SelectableRow[]): Set<number> {
  const next = new Set(sel);
  for (const r of visible) next.delete(r.index);
  return next;
}

export function invert(sel: Set<number>, visible: SelectableRow[]): Set<number> {
  const next = new Set(sel);
  for (const r of visible) {
    if (!r.selectable) continue;
    if (next.has(r.index)) next.delete(r.index);
    else next.add(r.index);
  }
  return next;
}

/**
 * A click on a row's checkbox. With Shift and an earlier click (anchor), every
 * visible selectable row between the two gets the clicked row's new state.
 */
export function clickRow(sel: Set<number>, visible: SelectableRow[], index: number, shift: boolean,
                         anchor: number | null): Set<number> {
  const next = new Set(sel);
  const row = visible.find((r) => r.index === index);
  if (!row || !row.selectable) return next;
  const on = !sel.has(index);
  const a = anchor == null ? -1 : visible.findIndex((r) => r.index === anchor);
  const b = visible.findIndex((r) => r.index === index);
  if (shift && a >= 0) {
    const [lo, hi] = a < b ? [a, b] : [b, a];
    for (let i = lo; i <= hi; i++) {
      const r = visible[i];
      if (!r.selectable) continue;
      if (on) next.add(r.index);
      else next.delete(r.index);
    }
  } else if (on) next.add(index);
  else next.delete(index);
  return next;
}

/** Typed ranges: only rows that exist and can be selected; reports the ones skipped. */
export function selectRanges(sel: Set<number>, rows: SelectableRow[], indices: number[], replace: boolean) {
  const byIndex = new Map(rows.map((r) => [r.index, r]));
  const next = replace ? new Set<number>() : new Set(sel);
  let skipped = 0;
  for (const i of indices) {
    const r = byIndex.get(i);
    if (r && r.selectable) next.add(i);
    else skipped++;
  }
  return { selection: next, skipped };
}
