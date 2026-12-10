// Footer: page links, data and code attributions, and the simulation-mode note.
import { Container } from "@/components/ui/container";
import { Wordmark } from "./site-header";

const PAGE_LINKS = [
  { href: "/console", label: "Console" },
  { href: "#how", label: "How it works" },
  { href: "#agents", label: "Agents" },
  { href: "#safety", label: "Safety" },
];

const ATTRIBUTION = [
  { href: "https://www.openstreetmap.org/copyright", label: "© OpenStreetMap contributors" },
  { href: "https://open-meteo.com/", label: "Weather data by Open-Meteo.com" },
  { href: "https://openrouteservice.org/", label: "Routing by openrouteservice" },
  { href: "https://github.com/Subhan-code/Amicro--Micro-transitions-", label: "Motion components: amicro (MIT)" },
];

function LinkColumn({ title, links }: { title: string; links: { href: string; label: string }[] }) {
  return (
    <div>
      <h2 className="font-mono text-xs font-normal text-fg-3">{title}</h2>
      <ul className="mt-3">
        {links.map((l) => (
          <li key={l.href}>
            <a href={l.href} className="inline-flex min-h-11 items-center text-sm text-fg-2 no-underline hover:text-fg hover:underline sm:min-h-9">
              {l.label}
            </a>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function SiteFooter({ simulationMode }: { simulationMode: boolean }) {
  return (
    <footer className="border-t border-line">
      <Container className="grid gap-10 py-14 md:grid-cols-[1.4fr_1fr_1.2fr]">
        <div>
          <Wordmark />
          <p className="mt-3 max-w-xs text-sm leading-relaxed text-fg-2">
            Agentic relief dispatch: code decides, people approve the risky calls, Gemini explains.
          </p>
          {simulationMode && (
            <p className="mt-4 font-mono text-xs text-fg-3">Simulation mode: synthetic stock, fleet and weather.</p>
          )}
        </div>
        <LinkColumn title="Pages" links={PAGE_LINKS} />
        <div className="attribution">
          <LinkColumn title="Attribution" links={ATTRIBUTION} />
        </div>
      </Container>
    </footer>
  );
}
