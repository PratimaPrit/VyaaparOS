import { useState, type ReactNode } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

export const PAGE_SIZE = 10;

/** Shows one page of `items` through `children` plus Previous/Next controls.
 *  A change of `reset` (the list's search or filter) goes back to the first page. */
export function Paged<T>({ items, reset = "", label, size = PAGE_SIZE, children }: {
  items: T[];
  reset?: string;
  /** What is listed, for the controls' accessible name: "Bills", "Orders"… */
  label: string;
  size?: number;
  children: (rows: T[]) => ReactNode;
}) {
  const [page, setPage] = useState(0);
  const [seen, setSeen] = useState(reset);
  if (seen !== reset) {
    setSeen(reset);
    setPage(0);
  }
  const pages = Math.max(1, Math.ceil(items.length / size));
  // Rows can disappear (a bill marked paid under the Overdue filter): stay on a real page.
  const current = Math.min(page, pages - 1);
  const start = current * size;
  return (
    <>
      {children(items.slice(start, start + size))}
      {pages > 1 && (
        <nav className="pager" aria-label={label + " pages"}>
          <span className="muted">
            {start + 1}–{Math.min(start + size, items.length)} of {items.length}
          </span>
          <button type="button" disabled={current === 0} onClick={() => setPage(current - 1)}>
            <ChevronLeft size={15} /> Previous
          </button>
          <span aria-current="page">Page {current + 1} of {pages}</span>
          <button type="button" disabled={current === pages - 1} onClick={() => setPage(current + 1)}>
            Next <ChevronRight size={15} />
          </button>
        </nav>
      )}
    </>
  );
}
