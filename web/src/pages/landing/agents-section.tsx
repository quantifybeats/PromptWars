// 03 Agents: the five ADK agents (app/agents/*.py) and the real workflow node order
// (app/agents/coordinator.py build_workflow).
import { MacTerminal } from "@/components/amicro/mac-terminal";
import { ScrollReveal } from "@/components/amicro/scroll-reveal";
import { Container } from "@/components/ui/container";
import { SectionIntro } from "./section-intro";

const AGENTS = [
  {
    name: "WeatherHazardAgent",
    body: "Samples the weather grid over the operating area and merges readings past a threshold into hazard polygons with an expiry. If the feed is down, it keeps the last known hazards.",
  },
  { name: "FleetAgent", body: "Reads every truck's position, capacity and status: idle, en route or held." },
  {
    name: "InventoryAgent",
    body: "Knows each depot's stock. Reservations go through a repository transaction, so stock is never oversold.",
  },
  {
    name: "RoutingAgent",
    body: "Applies the safe-routing rule to each truck's stops: avoid the hazards, filter alternatives, or report that no safe route exists.",
  },
  {
    name: "DispatchCoordinator",
    body: "Runs the others as an ADK Workflow, commits orders through the guardrail, then asks Gemini once for a plain-language rationale.",
  },
];

const NODES: { names: string[]; note: string }[] = [
  { names: ["weather_hazard_agent", "fleet_agent", "inventory_agent"], note: "in parallel" },
  { names: ["gather_join"], note: "wait for all three" },
  { names: ["plan_allocation"], note: "OR-Tools min-cost flow + CVRPTW" },
  { names: ["routing_agent"], note: "safe-routing rule" },
  { names: ["commit_orders"], note: "guardrail, stock transaction, audit" },
  { names: ["dispatch_coordinator"], note: "one guarded Gemini call" },
];

export function AgentsSection() {
  return (
    <section id="agents" aria-labelledby="agents-title" className="scroll-mt-16 border-t border-line">
      <Container className="py-20 sm:py-28">
        <SectionIntro index={3} label="Agents" id="agents-title" title="The agents behind every dispatch.">
          Five specialised agents, each with one job. Only the last one talks to a language model, and only to explain.
        </SectionIntro>
        <div className="mt-14 grid gap-12 lg:grid-cols-[1fr_1.1fr] lg:gap-16">
          <ScrollReveal>
            <ul className="divide-y divide-line border-y border-line">
              {AGENTS.map((a) => (
                <li key={a.name} className="py-5">
                  <h3 className="font-mono text-sm text-fg">{a.name}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-fg-2">{a.body}</p>
                </li>
              ))}
            </ul>
          </ScrollReveal>
          <ScrollReveal delay={0.1} className="min-w-0">
            <MacTerminal title="dispatch_workflow: ADK node order for one request">
              <ol className="space-y-3">
                {NODES.map((step, i) => (
                  <li key={step.names[0]} className="grid grid-cols-[2ch_1fr] gap-x-3">
                    <span aria-hidden="true" className="text-fg-3">
                      {i + 1}
                    </span>
                    <span className="min-w-0">
                      {step.names.map((n) => (
                        <span key={n} className="block break-words">
                          {n}
                        </span>
                      ))}
                      <span className="block text-fg-3">
                        <span aria-hidden="true"># </span>
                        {step.note}
                      </span>
                    </span>
                  </li>
                ))}
              </ol>
            </MacTerminal>
          </ScrollReveal>
        </div>
      </Container>
    </section>
  );
}
