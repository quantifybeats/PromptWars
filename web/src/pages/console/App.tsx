// Operator console: request form + activity, map, operational tables. The API (app/api.py) is
// the source of truth; nothing numeric is decided here.
import { useRef, useState, type ReactNode } from "react";
import { MotionConfig } from "motion/react";
import { Skeleton } from "@/components/amicro/skeleton";
import { api, errorMessage } from "@/lib/api";
import type { PageConfig } from "@/lib/config";
import { fmtTime } from "@/lib/format";
import type { DispatchResult, StateSnapshot } from "@/lib/types";
import { ActivityPanel } from "./ActivityPanel";
import { PENDING, tickSummary, type TickReport } from "./changes";
import { MapPanel } from "./MapPanel";
import { RequestForm, type FormHandle } from "./RequestForm";
import { OrdersTable, OtherTables, sortOrders } from "./tables";
import { btn, Eyebrow, hintCls } from "./ui";
import { useLive } from "./useLive";

const SECTIONS: [string, string][] = [
  ["#request-heading", "New request"],
  ["#activity-heading", "Activity"],
  ["#map-heading", "Map"],
  ["#orders-table", "Orders"],
  ["#vehicles-table", "Vehicles"],
  ["#hazards-table", "Hazards"],
  ["#depots-table", "Depot stock"],
  ["#audit-table", "Audit trail"],
];

function focusOrderRow(id: string) {
  document.querySelector<HTMLElement>(`#orders-table th[data-order-id="${CSS.escape(id)}"]`)?.focus();
}

export function App({ cfg }: { cfg: PageConfig }) {
  const { ctl, snapshot, paused, online, lastUpdated, liveText, alertText, log, mainRef, dismissRef } = useLive(cfg.pollMs);
  const formRef = useRef<FormHandle>(null);
  const tokenRef = useRef<HTMLInputElement>(null);
  const decidingRef = useRef(new Set<string>());
  const [deciding, setDeciding] = useState<ReadonlySet<string>>(new Set());
  const tickingRef = useRef(false);
  const [ticking, setTicking] = useState(false);
  const [result, setResult] = useState<DispatchResult | null>(null);

  /** X-Operator-Token header when the operator typed one (memory only, never stored). */
  const operatorHeaders = (): Record<string, string> => {
    const token = tokenRef.current?.value.trim();
    return token ? { "X-Operator-Token": token } : {};
  };

  async function decide(id: string, action: "approve" | "reject") {
    if (decidingRef.current.has(id)) return; // aria-disabled while in flight
    decidingRef.current.add(id);
    setDeciding(new Set(decidingRef.current));
    const res = await api(`/api/orders/${encodeURIComponent(id)}/${action}`, { method: "POST", headers: operatorHeaders() });
    decidingRef.current.delete(id);
    setDeciding(new Set(decidingRef.current));
    const lead = res.ok
      ? `Order ${id} ${action === "approve" ? "approved and dispatched" : "rejected"}.`
      : `Order ${id} not ${action === "approve" ? "approved" : "rejected"}. ${errorMessage(res)}`;
    await ctl.refresh({ lead, ownOrders: new Set([id]) });
    // The orders table moves focus off a removed button itself; this only catches a lost focus.
    if (!document.activeElement || document.activeElement === document.body) focusOrderRow(id);
  }

  async function tick() {
    if (!cfg.simulationMode || tickingRef.current) return;
    tickingRef.current = true;
    setTicking(true);
    const res = await api<TickReport>("/api/simulate/tick", { method: "POST", headers: operatorHeaders() });
    tickingRef.current = false;
    setTicking(false);
    if (!res.ok || !res.data) {
      ctl.announce(`Simulation not advanced. ${errorMessage(res)}`);
      return;
    }
    // Re-routed / held counts go only to the hazard alert.
    await ctl.refresh({ tick: res.data, lead: tickSummary(res.data, fmtTime(res.data.now)) });
  }

  async function onDispatched(res: DispatchResult, summary: string) {
    setResult(res); // plain text only, labelled, apart from the decision table
    await ctl.refresh({ lead: summary, ownOrders: new Set(res.orders.map((o) => o.id)) });
  }

  const pending = snapshot ? sortOrders(snapshot.orders.filter((o) => o.status === PENDING)) : [];

  return (
    <MotionConfig reducedMotion="user">
      <a
        href="#main"
        className="sr-only z-50 rounded-md bg-accent px-4 py-2 text-on-accent focus:not-sr-only focus:absolute focus:top-3 focus:left-3"
      >
        Skip to main content
      </a>

      <header className="border-b border-line bg-bg">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-x-6 gap-y-2 px-4 py-3 sm:px-6">
          <p className="m-0 flex items-center gap-2.5 text-[15px]">
            <a href="/" className="inline-flex items-center gap-2 font-medium text-fg no-underline hover:underline">
              <Mark />
              ReliefSwarm
            </a>
            <span aria-hidden="true" className="text-fg-3">
              /
            </span>
            <span className="text-fg-2">Console</span>
          </p>
          {cfg.simulationMode && (
            <p className="m-0 inline-flex items-center gap-2 rounded-full border border-line-strong px-3 py-1 font-mono text-[12px] text-fg-2">
              <span aria-hidden="true" className="size-1.5 shrink-0 rounded-full bg-accent-ink" />
              Simulation mode: synthetic stock, fleet and weather
            </p>
          )}
        </div>
      </header>

      <div className="mx-auto max-w-[1600px] px-4 sm:px-6 lg:grid lg:grid-cols-[12rem_minmax(0,1fr)] lg:gap-8">
        {/* Targets are headings / tables with tabindex=-1, so focus follows the link. */}
        <nav aria-label="Page sections" className="border-b border-line py-3 lg:border-0 lg:py-8">
          <ul className="m-0 flex list-none flex-wrap gap-x-4 gap-y-1 p-0 text-sm lg:sticky lg:top-8 lg:flex-col lg:gap-0.5">
            {SECTIONS.map(([href, text]) => (
              <li key={href}>
                <a
                  href={href}
                  className="inline-flex w-full items-center justify-between gap-3 rounded-md py-1 text-fg-2 no-underline hover:text-fg lg:px-2.5 lg:py-1.5 lg:hover:bg-raised"
                >
                  {text}
                  {href === "#orders-table" && pending.length > 0 && (
                    <span className="font-mono text-[12px] text-warn">{pending.length} held</span>
                  )}
                </a>
              </li>
            ))}
          </ul>
        </nav>

        <main
          id="main"
          ref={mainRef}
          tabIndex={-1}
          data-state={snapshot ? "loaded" : "loading"}
          className="flex min-w-0 flex-col gap-6 py-6 outline-none lg:py-8"
        >
          <div className="flex flex-col gap-2">
            <Eyebrow>console / dispatch</Eyebrow>
            <h1 className="m-0 text-3xl font-medium tracking-tight sm:text-4xl">Dispatch console</h1>
            <p className="m-0 max-w-2xl text-[15px] leading-relaxed text-fg-2">
              Relief supply dispatch that routes trucks around live weather hazards. Large or unsafe orders wait for a
              person.
            </p>
          </div>

          {/* Assertive: only hazards / holds on active routes; empty from load. */}
          <div className={alertText ? "flex flex-wrap items-start justify-between gap-3 rounded-xl border-2 border-danger bg-danger-bg p-4" : ""}>
            <p id="hazard-alert" role="alert" aria-live="assertive" aria-atomic="true" className="m-0 min-w-0 flex-1 font-medium text-fg">
              {alertText}
            </p>
            <button type="button" id="hazard-dismiss" ref={dismissRef} hidden={!alertText} className={btn("secondary", "sm")} onClick={ctl.dismissAlert}>
              Dismiss hazard alert
            </button>
          </div>

          <Stats state={snapshot} pending={pending.length} />

          <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,3fr)_minmax(20rem,2fr)]">
            <RequestForm
              ref={formRef}
              cfg={cfg}
              announce={ctl.announce}
              addLog={ctl.addLog}
              onDispatched={onDispatched}
              pendingCount={pending.length}
              onReview={() => pending[0] && focusOrderRow(pending[0].id)}
            />
            <ActivityPanel
              cfg={cfg}
              liveText={liveText}
              lastUpdated={lastUpdated}
              live={!paused && online && snapshot !== null}
              paused={paused}
              onTogglePause={ctl.togglePause}
              tickBusy={ticking}
              onTick={() => void tick()}
              tokenRef={tokenRef}
              result={result}
              log={log}
            />
          </div>

          <MapPanel cfg={cfg} state={snapshot} onPick={(p) => formRef.current?.setLocation(p)} />

          <section aria-labelledby="data-heading" className="flex flex-col gap-4">
            <div>
              <Eyebrow>04 / data</Eyebrow>
              <h2 id="data-heading" tabIndex={-1} className="mt-1 mb-1 text-xl font-medium tracking-tight">
                Operational data
              </h2>
              <p className={hintCls}>Everything on the map, as tables. Each status is written out; the coloured dot only repeats it.</p>
            </div>
            <OrdersTable orders={snapshot?.orders ?? null} busy={deciding} onDecide={(id, action) => void decide(id, action)} />
            <OtherTables state={snapshot} />
          </section>
        </main>
      </div>

      <footer className="border-t border-line">
        <div className="mx-auto max-w-[1600px] flex flex-col gap-1 px-4 py-6 text-[13px] text-fg-2 sm:px-6">
          <p className="m-0">
            Credits are under the map. Map library: <a href="https://leafletjs.com/">Leaflet</a>. Map data ODbL; weather data CC BY 4.0.
          </p>
          <p className="m-0">
            AI explains decisions; allocation, routing, hazard checks and approval limits are computed by deterministic, tested
            code. Every decision is recorded in the audit trail.
          </p>
        </div>
      </footer>
    </MotionConfig>
  );
}

function Mark() {
  return (
    <svg aria-hidden="true" width="18" height="18" viewBox="0 0 18 18" className="shrink-0">
      <rect x="0.5" y="0.5" width="17" height="17" rx="4" className="fill-accent" />
      <path d="M5 9h8M9 5v8" className="stroke-on-accent" strokeWidth="2" strokeLinecap="round" />
    </svg>
  );
}

function Stat({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0 rounded-xl border border-line bg-surface px-4 py-3.5">
      <dt className="font-mono text-[12px] text-fg-2">{label}</dt>
      <dd className="m-0 mt-1.5 text-2xl font-medium tabular-nums tracking-tight">{children}</dd>
    </div>
  );
}

/** Headline counts from the latest snapshot (all also in the tables below). */
function Stats({ state, pending }: { state: StateSnapshot | null; pending: number }) {
  if (!state) {
    return (
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <span className="sr-only">Loading current state&hellip;</span>
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} className="h-[4.75rem] rounded-xl" />
        ))}
      </div>
    );
  }
  const enRoute = state.vehicles.filter((v) => v.status === "EN_ROUTE").length;
  const delivered = state.orders.filter((o) => o.status === "DELIVERED").length;
  return (
    <dl className="m-0 grid grid-cols-2 gap-3 lg:grid-cols-4">
      <Stat label="Awaiting approval">
        <span className={pending ? "text-warn" : undefined}>{pending}</span>
      </Stat>
      <Stat label="Trucks en route">
        {enRoute}
        <span className="text-base text-fg-2"> of {state.vehicles.length}</span>
      </Stat>
      <Stat label="Active hazards">{state.hazards.length}</Stat>
      <Stat label="Orders delivered">{delivered}</Stat>
    </dl>
  );
}
