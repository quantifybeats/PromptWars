// 04 Safety: the guardrails as figures. Every number comes from the page config (server settings)
// or the live snapshot; each figure names its source.
import { DitherDonutChart } from "@/components/amicro/dither-donut-chart";
import { ScrollReveal } from "@/components/amicro/scroll-reveal";
import { Container } from "@/components/ui/container";
import type { PageConfig } from "@/lib/config";
import { cn } from "@/lib/utils";
import { SectionIntro } from "./section-intro";
import { plural, summarise } from "./summary";
import type { LiveState } from "./use-live-state";

interface Figure {
  value: string;
  unit?: string;
  body: string;
  source: string;
  accent?: boolean;
  /** A code word rather than a number: set smaller so it stays on one line. */
  word?: boolean;
}

function figures(config: PageConfig): Figure[] {
  const llm = config.maxLlmCallsPerRequest;
  return [
    {
      value: config.autoApproveMaxUnits.toLocaleString(),
      unit: "units",
      body: "Auto-dispatch limit for a whole request. Above it the order waits for a person, and splitting it across trucks does not get around that.",
      source: "AUTO_APPROVE_MAX_UNITS",
      accent: true,
    },
    {
      value: String(llm),
      unit: llm === 1 ? "LLM call" : "LLM calls",
      body: "Per request, at most. Gemini explains a plan already committed in code. If it fails, a template explains instead and dispatch carries on.",
      source: "MAX_LLM_CALLS_PER_REQUEST",
    },
    {
      value: "NO_SAFE_ROUTE",
      body: "Routes are never fabricated. If every candidate crosses a hazard, the order is held, and approving it re-checks fresh weather first.",
      source: "app/tools/routing.py",
      word: true,
    },
    {
      value: "SHA-256",
      body: "Every decision lands in an audit log where each event stores the hash of the one before, so a missing or edited event shows.",
      source: "app/tools/audit.py",
      word: true,
    },
  ];
}

export function SafetySection({ live, config }: { live: LiveState; config: PageConfig }) {
  const summary = live.status === "loaded" ? summarise(live.data) : null;
  return (
    <section id="safety" aria-labelledby="safety-title" className="scroll-mt-16 border-t border-line">
      <Container className="py-20 sm:py-28">
        <SectionIntro index={4} label="Safety" id="safety-title" title="Autonomous where it is safe. Human where it is not.">
          The language model decides nothing numeric. Allocation, routes, hazard checks and approval thresholds are typed,
          tested code.
        </SectionIntro>
        <ScrollReveal delay={0.1} className="mt-14">
          <ul className="grid gap-px overflow-hidden rounded-xl border border-line bg-line md:grid-cols-2">
            {figures(config).map((f) => (
              <li key={f.source} className="flex flex-col bg-bg p-6 sm:p-8">
                <p
                  className={cn(
                    "flex flex-wrap items-baseline gap-x-3 self-start",
                    f.accent && "rounded-md bg-accent px-3 py-1 text-on-accent",
                  )}
                >
                  <span
                    className={cn(
                      "font-medium leading-none tracking-[-0.04em] [overflow-wrap:anywhere]",
                      f.word ? "text-[clamp(1.5rem,2.5vw+0.75rem,2.75rem)] sm:py-2.5" : "text-[clamp(2.25rem,4vw+1rem,4rem)]",
                    )}
                  >
                    {f.value}
                  </span>
                  {f.unit && <span className={cn("text-lg", f.accent ? "text-on-accent" : "text-fg-2")}>{f.unit}</span>}
                </p>
                <p className="mt-6 max-w-md text-sm leading-relaxed text-fg-2">{f.body}</p>
                <p className="mt-auto pt-6 font-mono text-xs text-fg-3">{f.source}</p>
              </li>
            ))}
          </ul>
        </ScrollReveal>
        {summary && (
          <ScrollReveal className="mt-6">
            <div className="grid gap-8 rounded-xl border border-line p-6 sm:p-8 lg:grid-cols-[1fr_1.4fr] lg:items-center">
              <div>
                <h3 className="text-lg font-medium text-fg">Stock the planner can draw on</h3>
                <p className="mt-2 text-sm leading-relaxed text-fg-2">
                  Live from the console, summed across {plural(summary.depots.length, "depot")}. Reservations are a
                  transaction against these figures, so a race holds an order instead of overselling.
                </p>
              </div>
              <DitherDonutChart
                caption="Stock on hand by item, across all depots"
                unit="units"
                segments={summary.stockByItem.map((s) => ({ id: s.item, label: s.label, value: s.units }))}
              />
            </div>
          </ScrollReveal>
        )}
      </Container>
    </section>
  );
}
