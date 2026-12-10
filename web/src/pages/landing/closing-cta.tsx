// Final call to action.
import { ScrollReveal } from "@/components/amicro/scroll-reveal";
import { ButtonLink } from "@/components/ui/button-link";
import { Container } from "@/components/ui/container";

export function ClosingCta() {
  return (
    <section aria-labelledby="cta-title" className="border-t border-line">
      <Container className="py-24 text-center sm:py-32">
        <ScrollReveal>
          <h2 id="cta-title" className="text-[clamp(2.25rem,5vw+0.5rem,4rem)] font-medium leading-[1.02] tracking-[-0.035em] text-fg">
            Watch it plan a delivery.
          </h2>
          <p className="mx-auto mt-5 max-w-xl text-base leading-relaxed text-fg-2">
            Open the console, submit a relief request, then advance the simulation: a storm forms, trucks re-route, and held
            orders wait for you.
          </p>
          <div className="mt-8 flex flex-col justify-center gap-3 min-[420px]:flex-row">
            <ButtonLink href="/console">Open console</ButtonLink>
            <ButtonLink href="#how" variant="secondary">
              Read how it works
            </ButtonLink>
          </div>
        </ScrollReveal>
      </Container>
    </section>
  );
}
