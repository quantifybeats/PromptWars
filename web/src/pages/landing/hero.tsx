// Hero: the promise in one line, the two next steps, and the live console preview below.
import { FadeUp } from "@/components/amicro/fade-up";
import { TextReveal } from "@/components/amicro/text-reveal";
import { ButtonLink } from "@/components/ui/button-link";
import { Container } from "@/components/ui/container";
import { SectionLabel } from "@/components/ui/section-label";
import { LivePreview } from "./live-preview";
import type { LiveState } from "./use-live-state";

export function Hero({ live, simulationMode }: { live: LiveState; simulationMode: boolean }) {
  return (
    <Container className="pb-20 pt-16 text-center sm:pt-24 lg:pb-28">
      <SectionLabel>Disaster relief dispatch</SectionLabel>
      <h1 className="mx-auto mt-5 max-w-4xl text-[clamp(2.5rem,6vw+0.75rem,4.5rem)] font-medium leading-[1.02] tracking-[-0.035em] text-fg">
        <TextReveal text={"Agentic relief\ndispatch"} />
      </h1>
      <FadeUp delay={0.25}>
        <p className="mx-auto mt-6 max-w-2xl text-base leading-relaxed text-fg-2 sm:text-lg">
          Specialised Google ADK agents watch the weather, track trucks and stock, and plan routes around storms. Code makes
          every decision, a person approves anything risky, and Gemini explains the result in plain language.
        </p>
        <div className="mt-8 flex flex-col justify-center gap-3 min-[420px]:flex-row">
          <ButtonLink href="/console">Open console</ButtonLink>
          <ButtonLink href="#how" variant="secondary">
            How it works
          </ButtonLink>
        </div>
      </FadeUp>
      <FadeUp delay={0.45} yOffset={28} className="mt-14 sm:mt-20">
        <LivePreview live={live} simulationMode={simulationMode} />
      </FadeUp>
    </Container>
  );
}
