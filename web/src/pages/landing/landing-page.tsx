// The public landing page. One poller feeds the live preview, the hazard radar and the stock chart.
import type { PageConfig } from "@/lib/config";
import { AgentsSection } from "./agents-section";
import { ClosingCta } from "./closing-cta";
import { Hero } from "./hero";
import { HowSection } from "./how-section";
import { RolesSection } from "./roles-section";
import { SafetySection } from "./safety-section";
import { ServicesSection } from "./services-section";
import { SiteFooter } from "./site-footer";
import { SiteHeader } from "./site-header";
import { useLiveState } from "./use-live-state";

export function LandingPage({ config }: { config: PageConfig }) {
  const live = useLiveState(config.pollMs);
  return (
    <div className="min-h-screen bg-bg text-fg">
      <SiteHeader />
      {/* Vertical hairline rails along the page column, as in a blueprint. */}
      <div className="mx-auto max-w-6xl lg:border-x lg:border-line">
        <main id="main" tabIndex={-1} className="outline-none">
          <Hero live={live} simulationMode={config.simulationMode} />
          <HowSection live={live} config={config} />
          <ServicesSection />
          <AgentsSection />
          <SafetySection live={live} config={config} />
          <RolesSection />
          <ClosingCta />
        </main>
        <SiteFooter simulationMode={config.simulationMode} />
      </div>
    </div>
  );
}
