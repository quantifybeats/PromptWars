// The hero's framed console preview, built from live GET /api/state data (never an image).
// Updates silently on each poll (no live region): the console is where operators act on changes.
import { ArrowRight } from "lucide-react";
import { fmtTime, statusLabel } from "@/lib/format";
import type { Vehicle, VehicleStatus } from "@/lib/types";
import { cn } from "@/lib/utils";
import { plural, summarise, type Summary } from "./summary";
import type { LiveState } from "./use-live-state";

const FLEET_ROWS = 6;

export function LivePreview({ live, simulationMode }: { live: LiveState; simulationMode: boolean }) {
  const summary = live.status === "loaded" ? summarise(live.data) : null;
  return (
    <section
      id="live"
      aria-labelledby="live-title"
      aria-busy={live.status === "loading"}
      data-state={live.status}
      className="overflow-hidden rounded-xl border border-line-strong bg-surface text-left"
    >
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-4 py-3">
        <span aria-hidden="true" className="flex gap-1.5">
          <span className="size-2.5 rounded-full border border-line-strong" />
          <span className="size-2.5 rounded-full border border-line-strong" />
          <span className="size-2.5 rounded-full border border-line-strong" />
        </span>
        <h2 id="live-title" className="font-mono text-xs font-normal text-fg-2">
          Live snapshot of the console
        </h2>
        <p className="ml-auto flex items-center gap-3 font-mono text-xs text-fg-3">
          {simulationMode && <span className="rounded border border-line-strong px-1.5 py-0.5">Simulated data</span>}
          {summary && <span>As of {fmtTime(summary.now)}</span>}
        </p>
      </div>
      {live.status === "loading" && <PreviewSkeleton />}
      {live.status === "error" && (
        <p className="px-5 py-10 text-sm text-fg-2">
          Live data is unavailable right now. The console shows the same figures once the server is reachable.
        </p>
      )}
      {summary && <PreviewBody summary={summary} />}
    </section>
  );
}

function PreviewBody({ summary: s }: { summary: Summary }) {
  return (
    <div>
      <dl className="grid grid-cols-1 gap-px border-b border-line bg-line min-[420px]:grid-cols-2 lg:grid-cols-4">
        <Stat
          metric="en-route"
          label="Trucks en route"
          value={s.vehicles.byStatus.EN_ROUTE}
          suffix={`of ${s.vehicles.total}`}
          note={`${s.vehicles.byStatus.IDLE} idle, ${s.vehicles.byStatus.HELD} held`}
        />
        <Stat
          metric="awaiting"
          label="Awaiting approval"
          value={s.awaitingApproval}
          note={s.awaitingApproval === 1 ? "order held for a person" : "orders held for a person"}
        />
        <Stat
          metric="hazards"
          label="Active hazards"
          value={s.hazards.length}
          note={
            s.hazardsBySeverity.length
              ? s.hazardsBySeverity.map(([sev, n]) => `${n} ${statusLabel(sev)[0].toLowerCase()}`).join(", ")
              : "No active weather hazard"
          }
        />
        <Stat metric="stock" label="Stock on hand" value={s.stockTotal} suffix="units" note={`across ${plural(s.depots.length, "depot")}`} />
      </dl>
      <div className="grid gap-px bg-line md:grid-cols-[1.4fr_1fr]">
        <FleetPanel fleet={s.fleet} />
        <DepotPanel depots={s.depots} />
      </div>
      <div className="flex justify-end border-t border-line px-4 py-2">
        <a href="/console" className="inline-flex min-h-11 items-center gap-1.5 text-sm font-medium text-accent-ink">
          Open the full console <ArrowRight aria-hidden="true" className="size-4" strokeWidth={1.5} />
        </a>
      </div>
    </div>
  );
}

function Stat({ metric, label, value, suffix, note }: { metric: string; label: string; value: number; suffix?: string; note: string }) {
  return (
    <div className="bg-surface px-5 py-4">
      <dt className="font-mono text-xs text-fg-3">{label}</dt>
      <dd className="mt-2 flex items-baseline gap-1.5">
        <span data-metric={metric} className="text-3xl font-medium tabular-nums tracking-tight text-fg">
          {value.toLocaleString()}
        </span>
        {suffix && <span className="text-sm text-fg-2">{suffix}</span>}
      </dd>
      <dd className="mt-1 text-xs text-fg-2">{note}</dd>
    </div>
  );
}

/** Status shape repeats the word (never colour alone): hollow = idle, filled = en route, square = held. */
const MARKER: Record<VehicleStatus, string> = {
  IDLE: "rounded-full border border-control",
  EN_ROUTE: "rounded-full bg-accent-ink",
  HELD: "rounded-[1px] bg-warn",
};

function FleetPanel({ fleet }: { fleet: Vehicle[] }) {
  const shown = fleet.slice(0, FLEET_ROWS);
  return (
    <div className="bg-surface px-5 py-4">
      <h3 id="live-fleet" className="font-mono text-xs font-normal text-fg-3">
        Fleet
      </h3>
      <table aria-labelledby="live-fleet" className="mt-2 w-full text-sm">
        <thead className="sr-only">
          <tr>
            <th scope="col">Truck</th>
            <th scope="col">Status</th>
            <th scope="col">Capacity</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((v) => (
            <tr key={v.id} className="border-t border-line first:border-t-0">
              <th scope="row" className="py-1.5 pr-3 text-left font-normal text-fg">
                {v.name}
              </th>
              <td className="py-1.5 pr-3 text-fg-2">
                <span aria-hidden="true" className={cn("mr-2 inline-block size-2 align-middle", MARKER[v.status])} />
                {statusLabel(v.status)[0]}
              </td>
              <td className="py-1.5 text-right tabular-nums text-fg-2">{v.capacity_units} units</td>
            </tr>
          ))}
        </tbody>
      </table>
      {fleet.length > shown.length && <p className="mt-2 text-xs text-fg-3">and {plural(fleet.length - shown.length, "more truck")}</p>}
    </div>
  );
}

function DepotPanel({ depots }: { depots: Summary["depots"] }) {
  const max = Math.max(1, ...depots.map((d) => d.units));
  return (
    <div className="bg-surface px-5 py-4">
      <h3 className="font-mono text-xs font-normal text-fg-3">Depot stock</h3>
      <ul className="mt-2 space-y-3">
        {depots.map((d) => (
          <li key={d.id}>
            <div className="flex items-baseline justify-between gap-3 text-sm">
              <span className="text-fg">{d.name}</span>
              <span className="shrink-0 tabular-nums text-fg-2">{d.units.toLocaleString()} units</span>
            </div>
            <div aria-hidden="true" className="mt-1.5 h-1 rounded-full bg-raised">
              <div className="h-full rounded-full bg-fg-3" style={{ width: `${(d.units / max) * 100}%` }} />
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

function PreviewSkeleton() {
  return (
    <div className="p-5">
      <p className="sr-only">Loading live data</p>
      <div aria-hidden="true" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="h-20 rounded-md bg-raised motion-safe:animate-pulse" />
        ))}
      </div>
      <div aria-hidden="true" className="mt-4 h-40 rounded-md bg-raised motion-safe:animate-pulse" />
    </div>
  );
}
