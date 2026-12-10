// Operational data tables: the text equivalent of the map. Rows are keyed, so unchanged rows keep
// their DOM nodes; when a focused control disappears (an Approve button after the order was
// decided) focus moves to its row header, else the table, never to <body>.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FocusEvent, type ReactNode } from "react";
import { Skeleton } from "@/components/amicro/skeleton";
import { fmtItems, fmtLatLng, fmtRoute, fmtTime, humanize, ITEMS, ringCentre } from "@/lib/format";
import type { AuditEvent, Depot, DispatchOrder, HazardZone, StateSnapshot, Vehicle } from "@/lib/types";
import { cn } from "@/lib/utils";
import { PENDING } from "./changes";
import { btn, Plate, Status } from "./ui";

const ORDER_RANK: Record<string, number> = { PENDING_HUMAN_APPROVAL: 0, DISPATCHED: 1, DELIVERED: 2, REJECTED: 3 };

export function sortOrders(orders: DispatchOrder[]): DispatchOrder[] {
  return [...orders].sort(
    (a, b) =>
      (ORDER_RANK[a.status] ?? 9) - (ORDER_RANK[b.status] ?? 9) ||
      b.updated_at.localeCompare(a.updated_at) ||
      a.id.localeCompare(b.id),
  );
}

/**
 * A wrapper that is a focusable, named scroll region only while its table overflows (so keyboard
 * users can scroll it); otherwise a plain div with no extra tab stop.
 */
function TableWrap({ captionId, children }: { captionId: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [region, setRegion] = useState(false);

  const sync = useCallback(() => {
    const wrap = ref.current;
    if (!wrap) return;
    if (wrap.scrollWidth > wrap.clientWidth + 1) setRegion(true);
    else if (document.activeElement !== wrap) setRegion(false); // never yank a focused region
  }, []);

  useLayoutEffect(sync); // content may have widened on this render
  useEffect(() => {
    const watch = new ResizeObserver(sync);
    if (ref.current) watch.observe(ref.current);
    return () => watch.disconnect();
  }, [sync]);

  return (
    <div
      ref={ref}
      className="table-wrap min-w-0 overflow-x-auto rounded-lg border border-line"
      role={region ? "region" : undefined}
      tabIndex={region ? 0 : undefined}
      aria-labelledby={region ? captionId : undefined}
    >
      {children}
    </div>
  );
}

interface FocusRecord {
  el: HTMLElement;
  focusKey?: string;
  rowKey?: string;
}

interface DataTableProps<T> {
  id: string;
  caption: string;
  columns: string[];
  rows: T[] | null; // null = still loading
  rowKey: (row: T) => string;
  cells: (row: T) => ReactNode;
  empty: string;
  rowClass?: (row: T) => string | undefined;
  note?: ReactNode;
}

const th = "border-b border-line px-3 py-2.5 text-left font-mono text-[12px] font-normal whitespace-nowrap text-fg-2";

function DataTable<T>({ id, caption, columns, rows, rowKey, cells, empty, rowClass, note }: DataTableProps<T>) {
  const tableRef = useRef<HTMLTableElement>(null);
  const bodyRef = useRef<HTMLTableSectionElement>(null);
  const focus = useRef<FocusRecord | null>(null);

  function onFocus(e: FocusEvent<HTMLTableSectionElement>) {
    const el = e.target as HTMLElement;
    focus.current = { el, focusKey: el.dataset.focusKey, rowKey: el.closest("tr")?.dataset.key };
  }

  function onBlur(e: FocusEvent<HTMLTableSectionElement>) {
    const next = e.relatedTarget as Node | null;
    if (next && bodyRef.current?.contains(next)) return; // onFocus records the new one
    if (next) {
      focus.current = null; // the operator moved on
      return;
    }
    // No new target: either the element is being removed (rescue below) or focus went nowhere.
    const el = e.target as HTMLElement;
    window.setTimeout(() => {
      if (focus.current?.el === el && el.isConnected && document.activeElement !== el) focus.current = null;
    }, 0);
  }

  // After every commit: if the focused control was moved or removed, put focus back sensibly.
  useLayoutEffect(() => {
    const rec = focus.current;
    const tbody = bodyRef.current;
    if (!rec || !tbody) return;
    const active = document.activeElement;
    if (active && active !== document.body) {
      if (!tbody.contains(active)) focus.current = null;
      return;
    }
    if (rec.el.isConnected) {
      rec.el.focus(); // a moved row loses focus in some browsers
      return;
    }
    const target =
      (rec.focusKey && tbody.querySelector<HTMLElement>(`[data-focus-key="${CSS.escape(rec.focusKey)}"]`)) ||
      (rec.rowKey && tbody.querySelector<HTMLElement>(`tr[data-key="${CSS.escape(rec.rowKey)}"] th[tabindex]`)) ||
      tableRef.current;
    target?.focus();
  });

  const captionId = `${id.replace(/-table$/, "")}-caption`;
  return (
    <div className="min-w-0">
      <TableWrap captionId={captionId}>
        <table id={id} ref={tableRef} tabIndex={-1} className="w-full border-collapse text-sm">
          <caption id={captionId} className="border-b border-line bg-surface px-3 py-3 text-left text-[15px] font-medium text-fg">
            {caption}
            {note && <> {note}</>}
          </caption>
          <thead>
            <tr>
              {columns.map((c) => (
                <th key={c} scope="col" className={th}>
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody ref={bodyRef} onFocus={onFocus} onBlur={onBlur} className="[&>tr:not(:last-child)>*]:border-b [&>tr>*]:border-line">
            {rows === null ? (
              <tr>
                <td colSpan={columns.length} className="px-3 py-3">
                  <span className="sr-only">Loading&hellip;</span>
                  <Skeleton className="h-4 w-2/3" />
                  <Skeleton className="mt-2 h-4 w-1/2" />
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={columns.length} className="px-3 py-3 text-fg-2">
                  {empty}
                </td>
              </tr>
            ) : (
              rows.map((row) => {
                const key = rowKey(row);
                return (
                  <tr key={key} data-key={key} className={rowClass?.(row)}>
                    {cells(row)}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </TableWrap>
    </div>
  );
}

const td = "px-3 py-2.5 align-top text-fg";
const rowTh = "px-3 py-2.5 text-left align-top font-normal";
const nowrap = cn(td, "whitespace-nowrap font-mono text-[13px] tabular-nums");
const why = cn(td, "min-w-[14rem] text-fg-2");

interface OrdersProps {
  orders: DispatchOrder[] | null;
  busy: ReadonlySet<string>;
  onDecide: (id: string, action: "approve" | "reject") => void;
}

export function OrdersTable({ orders, busy, onDecide }: OrdersProps) {
  const pending = orders?.filter((o) => o.status === PENDING).length ?? 0;
  return (
    <DataTable<DispatchOrder>
      id="orders-table"
      caption="Dispatch orders (awaiting approval first)"
      note={
        pending > 0 ? (
          <span className="ml-2 font-mono text-[12px] font-normal text-warn">{pending} held</span>
        ) : null
      }
      columns={["Order", "Status", "Items", "Depot", "Truck", "Route", "Reason", "Actions"]}
      rows={orders ? sortOrders(orders) : null}
      rowKey={(o) => o.id}
      empty="No orders yet. Submit a request above."
      // Held rows stand out by a bar + tint; the status word says it too.
      rowClass={(o) => (o.status === PENDING ? "bg-warn-bg shadow-[inset_3px_0_0_var(--warn)]" : undefined)}
      cells={(o) => {
        const inFlight = busy.has(o.id);
        return (
          <>
            <th scope="row" tabIndex={-1} data-order-id={o.id} data-focus-key={`order:${o.id}`} className={rowTh}>
              <Plate>{o.id}</Plate>
            </th>
            <td className={td}>
              <Status code={o.status} />
            </td>
            <td className={cn(td, "min-w-[8rem]")}>{fmtItems(o.items)}</td>
            <td className={td}>
              <Plate>{o.depot_id}</Plate>
            </td>
            <td className={td}>{o.vehicle_id ? <Plate>{o.vehicle_id}</Plate> : <span className="text-fg-2">Unassigned</span>}</td>
            <td className={nowrap}>{fmtRoute(o.route)}</td>
            <td className={why}>{o.reason}</td>
            <td className={cn(td, "whitespace-nowrap")} aria-busy={inFlight || undefined}>
              {o.status === PENDING ? (
                <span className="inline-flex items-center gap-2">
                  {/* Names carry the order id and contain the visible label (2.5.3). */}
                  <button
                    type="button"
                    className={btn("primary", "sm")}
                    aria-label={`Approve order ${o.id}`}
                    aria-disabled={inFlight || undefined}
                    data-action="approve"
                    data-id={o.id}
                    data-focus-key={`approve:${o.id}`}
                    onClick={() => onDecide(o.id, "approve")}
                  >
                    Approve
                  </button>
                  <button
                    type="button"
                    className={btn("danger", "sm")}
                    aria-label={`Reject order ${o.id}`}
                    aria-disabled={inFlight || undefined}
                    data-action="reject"
                    data-id={o.id}
                    data-focus-key={`reject:${o.id}`}
                    onClick={() => onDecide(o.id, "reject")}
                  >
                    Reject
                  </button>
                  {inFlight && <span className="text-[13px] text-fg-2">Working&hellip;</span>}
                </span>
              ) : (
                <span className="text-fg-2">None needed</span>
              )}
            </td>
          </>
        );
      }}
    />
  );
}

export function OtherTables({ state }: { state: StateSnapshot | null }) {
  return (
    <>
      <DataTable<Vehicle>
        id="vehicles-table"
        caption="Trucks"
        columns={["Truck", "Name", "Status", "Capacity (units)", "Position (lat, lng)", "Route"]}
        rows={state?.vehicles ?? null}
        rowKey={(v) => v.id}
        empty="No trucks."
        cells={(v) => (
          <>
            <th scope="row" className={rowTh}>
              <Plate>{v.id}</Plate>
            </th>
            <td className={td}>{v.name}</td>
            <td className={td}>
              <Status code={v.status} />
            </td>
            <td className={cn(td, "font-mono tabular-nums")}>{v.capacity_units}</td>
            <td className={nowrap}>{fmtLatLng(v.location)}</td>
            <td className={td}>{v.route_id ? <Plate>{v.route_id}</Plate> : <span className="text-fg-2">None</span>}</td>
          </>
        )}
      />
      <DataTable<HazardZone>
        id="hazards-table"
        caption="Weather hazard zones"
        columns={["Hazard", "Severity", "Reason", "Centre (lat, lng)", "Active from", "Expires"]}
        rows={state?.hazards ?? null}
        rowKey={(h) => h.id}
        empty="No active weather hazards."
        cells={(h) => (
          <>
            <th scope="row" className={rowTh}>
              <Plate>{h.id}</Plate>
            </th>
            <td className={td}>
              <Status code={h.severity} />
            </td>
            <td className={why}>{h.reason}</td>
            <td className={nowrap}>{fmtLatLng(ringCentre(h.ring))}</td>
            <td className={nowrap}>{fmtTime(h.starts_at)}</td>
            <td className={nowrap}>{fmtTime(h.expires_at)}</td>
          </>
        )}
      />
      <DataTable<Depot>
        id="depots-table"
        caption="Depot stock (units)"
        columns={["Depot", "Name", "Water", "Food", "Medical", "Shelter", "Position (lat, lng)"]}
        rows={state?.depots ?? null}
        rowKey={(d) => d.id}
        empty="No depots."
        cells={(d) => (
          <>
            <th scope="row" className={rowTh}>
              <Plate>{d.id}</Plate>
            </th>
            <td className={td}>{d.name}</td>
            {ITEMS.map((k) => (
              <td key={k} className={cn(td, "font-mono tabular-nums")}>
                {(d.stock[k] ?? 0).toLocaleString()}
              </td>
            ))}
            <td className={nowrap}>{fmtLatLng(d.location)}</td>
          </>
        )}
      />
      <DataTable<AuditEvent>
        id="audit-table"
        caption="Audit trail (latest 20 decisions, hash-chained)"
        columns={["Seq", "Time", "Actor", "Action", "Entity", "Outcome", "Reason", "Hash"]}
        rows={state?.audit ?? null}
        rowKey={(a) => String(a.seq)}
        empty="No decisions recorded yet."
        cells={(a) => (
          <>
            <th scope="row" className={cn(rowTh, "font-mono tabular-nums")}>
              {a.seq}
            </th>
            <td className={nowrap}>
              <time dateTime={a.timestamp}>{fmtTime(a.timestamp)}</time>
            </td>
            <td className={td}>
              <code className="font-mono text-[13px]">{a.actor}</code>
            </td>
            <td className={td}>{humanize(a.action)}</td>
            <td className={td}>
              <Plate>{a.entity_id}</Plate>
            </td>
            <td className={td}>{humanize(a.outcome)}</td>
            <td className={why}>{a.reason}</td>
            <td className={td}>
              <code className="font-mono text-[13px] text-fg-2">{a.hash.slice(0, 10)}</code>
            </td>
          </>
        )}
      />
    </>
  );
}
