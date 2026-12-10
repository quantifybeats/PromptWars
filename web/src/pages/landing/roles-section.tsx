// 05 Roles: who uses the console and which part of it they rely on.
import { ScrollReveal } from "@/components/amicro/scroll-reveal";
import { Container } from "@/components/ui/container";
import { SectionIntro } from "./section-intro";

const ROLES = [
  {
    role: "Dispatcher",
    tool: "Request form",
    body: "Enters a location, items, priority and deadline, and gets orders back with a plain-language rationale.",
  },
  {
    role: "Depot manager",
    tool: "Stock and orders tables",
    body: "Sees what each depot holds and which orders draw on it, with stock reserved the moment an order commits.",
  },
  {
    role: "Incident commander",
    tool: "Map, tables and approvals",
    body: "Follows hazards, trucks and routes on the map or in the matching tables, and approves or rejects held orders.",
  },
  {
    role: "Auditor",
    tool: "Audit trail",
    body: "Reads every decision in order, who or what made it and why, each event chained to the last.",
  },
];

export function RolesSection() {
  return (
    <section aria-labelledby="roles-title" className="border-t border-line">
      <Container className="py-20 sm:py-28">
        <SectionIntro index={5} label="Roles" id="roles-title" title="One console, four jobs." />
        <ScrollReveal delay={0.1} className="mt-12">
          <ol className="border-t border-line">
            {ROLES.map((r, i) => (
              <li key={r.role} className="grid gap-x-8 gap-y-2 border-b border-line py-8 md:grid-cols-[4ch_1.2fr_1fr]">
                <span aria-hidden="true" className="font-mono text-xs text-fg-3 md:pt-3">
                  {String(i + 1).padStart(2, "0")}
                </span>
                <h3 className="text-[clamp(1.75rem,2.5vw+1rem,2.75rem)] font-medium leading-tight tracking-[-0.03em] text-fg">{r.role}</h3>
                <div className="md:pt-2">
                  <p className="font-mono text-xs text-accent-ink">{r.tool}</p>
                  <p className="mt-2 text-sm leading-relaxed text-fg-2">{r.body}</p>
                </div>
              </li>
            ))}
          </ol>
        </ScrollReveal>
      </Container>
    </section>
  );
}
