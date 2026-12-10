// 02 Services: what each real service does here. Each sits behind a Protocol with an offline mock.
import { Boxes, Cloud, CloudSun, Database, MessageSquareText, Route } from "lucide-react";
import { CardHover, type CardHoverItem } from "@/components/amicro/card-hover";
import { ScrollReveal } from "@/components/amicro/scroll-reveal";
import { Container } from "@/components/ui/container";
import { SectionIntro } from "./section-intro";

const ICON = { className: "size-[18px]", strokeWidth: 1.5 } as const;

const SERVICES: CardHoverItem[] = [
  {
    id: "open-meteo",
    title: "Open-Meteo",
    meta: "Weather",
    icon: <CloudSun {...ICON} />,
    description: "Keyless current weather for a grid of points over the region, cached between refreshes to stay inside the free quota.",
  },
  {
    id: "ors",
    title: "openrouteservice",
    meta: "Routes",
    icon: <Route {...ICON} />,
    description: "Truck routes that avoid hazard polygons, or up to three alternatives, each re-checked by a shapely safety net.",
  },
  {
    id: "or-tools",
    title: "Google OR-Tools",
    meta: "Allocation and truck assignment",
    icon: <Boxes {...ICON} />,
    description: "Min-cost flow allocates stock across depots; a CVRPTW solver assigns trucks within capacity and deadlines.",
  },
  {
    id: "firestore",
    title: "Firestore",
    meta: "State and audit",
    icon: <Database {...ICON} />,
    description: "Inventory, fleet, orders and hazards, with stock reserved in a transaction and an append-only audit log.",
  },
  {
    id: "gemini",
    title: "Gemini via Google ADK",
    meta: "One explanation per request",
    icon: <MessageSquareText {...ICON} />,
    description: "An ADK Workflow runs the agents. One guarded Gemini call explains the committed plan and decides nothing.",
  },
  {
    id: "cloud-run",
    title: "Cloud Run",
    meta: "Hosting",
    icon: <Cloud {...ICON} />,
    description: "One container with JSON logs to Cloud Logging, scaling to zero when no one is using it.",
  },
];

export function ServicesSection() {
  return (
    <section aria-labelledby="services-title" className="border-t border-line">
      <Container className="py-20 sm:py-28">
        <SectionIntro index={2} label="Services" id="services-title" title="Connected to real services.">
          Each one sits behind a typed interface with an offline mock, so the whole demo runs with no keys and no network.
        </SectionIntro>
        <ScrollReveal delay={0.1} className="mt-12">
          <CardHover items={SERVICES} className="-m-1" />
        </ScrollReveal>
      </Container>
    </section>
  );
}
