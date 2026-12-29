// A scrolling list that only renders the rows in view (plus a few either side),
// so a 2000-entry playlist stays fast. Rows have a fixed height.
// onNearEnd fires when the last rows come into view (to load the next page).

import { useEffect, useRef, useState, type ReactNode } from "react";

interface Props<T> {
  rows: T[];
  rowHeight: number;
  render: (row: T, i: number) => ReactNode;
  rowKey: (row: T) => string | number;
  onNearEnd?: () => void;
  empty?: ReactNode;
  className?: string;
}

const OVERSCAN = 6;

export function VirtualList<T>({ rows, rowHeight, render, rowKey, onNearEnd, empty, className }: Props<T>) {
  const box = useRef<HTMLDivElement>(null);
  const [top, setTop] = useState(0);
  const [height, setHeight] = useState(600);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setHeight(el.clientHeight || 600));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const first = Math.max(0, Math.floor(top / rowHeight) - OVERSCAN);
  const last = Math.min(rows.length, Math.ceil((top + height) / rowHeight) + OVERSCAN);

  useEffect(() => {
    if (onNearEnd && rows.length > 0 && last >= rows.length - 3) onNearEnd();
  }, [last, rows.length, onNearEnd]);

  return (
    <div ref={box} className={"vlist " + (className ?? "")} onScroll={(e) => setTop(e.currentTarget.scrollTop)}>
      {rows.length === 0 ? empty : (
        <div style={{ height: rows.length * rowHeight, position: "relative" }}>
          {rows.slice(first, last).map((r, k) => (
            <div key={rowKey(r)} className="vrow" style={{ position: "absolute", top: (first + k) * rowHeight, height: rowHeight, left: 0, right: 0 }}>
              {render(r, first + k)}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
