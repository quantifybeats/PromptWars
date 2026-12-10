// 01 How it works: the problem, the four steps, and a radar of the live hazards.
import { RadarSweep } from "@/components/amicro/radar-sweep";
import { ScrollReveal } from "@/components/amicro/scroll-reveal";
import { Container } from "@/components/ui/container";
import type { PageConfig } from "@/lib/config";
import { SectionIntro } from "./section-intro";
import { hazardBlips, plural, summarise } from "./summary";
import type { LiveState } from "./use-live-state";

const STEPS = [
  {
    title: "Monitor",
    body: "The weather agent samples an Open-Meteo grid over the region and turns readings past a threshold into hazard zones that expire on their own.",
  },
  {
    title: "Plan",
    body: "OR-Tools splits the request across depots by min-cost flow, then assigns trucks within capacity and deadline (CVRPTW).",
  },
  {
    title: "Route",
    body: "Every route is checked against all active hazards with a safety buffer. When a new storm crosses a truck's remaining path, only that truck is re-routed or held.",
  },
  {
    title: "Decide",
    body: "A deterministic guardrail dispatches small, safely routed orders on its own. Everything else waits for a person.",
  },
];

export function HowSection({ live, config }: { live: LiveState; config: PageConfig }) {
  const hazards = live.status === "loaded" ? summarise(live.data).hazards : null;
  return (
    <section id="how" aria-labelledby="how-title" className="scroll-mt-16 border-t border-line">
      <Container className="py-20 sm:py-28">
        <div className="grid items-center gap-12 lg:grid-cols-[1.3fr_1fr]">
          <SectionIntro index={1} label="How it works" id="how-title" title="Storms move faster than spreadsheets.">
            In a cyclone, stock levels, truck positions and passable roads change by the hour. ReliefSwarm keeps them in one plan
            and re-checks it whenever the weather moves.
          </SectionIntro>
          <ScrollReveal delay={0.1} className="mx-auto w-full max-w-xs text-center">
            <RadarSweep blips={hazards ? hazardBlips(hazards, config.regionBounds) : []} className="w-full" />
            <p className="mt-4 font-mono text-xs text-fg-3">
              {hazards === null
                ? "Hazard monitoring"
                : `${hazards.length ? plural(hazards.length, "active hazard") : "No active hazards"} in the operating region`}
            </p>
          </ScrollReveal>
        </div>
        <ol className="mt-16 grid gap-px overflow-hidden rounded-xl border border-line bg-line sm:grid-cols-2 lg:grid-cols-4">
          {STEPS.map((step, i) => (
            <li key={step.title} className="bg-bg p-6">
              <p aria-hidden="true" className="font-mono text-xs text-fg-3">
                {String(i + 1).padStart(2, "0")}
              </p>
              <h3 className="mt-6 text-lg font-medium text-fg">{step.title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-fg-2">{step.body}</p>
            </li>
          ))}
        </ol>
      </Container>
    </section>
  );
}
