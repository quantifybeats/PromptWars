// Shared opening of each content section: numbered mono label, h2, optional lead paragraph.
import type { ReactNode } from "react";
import { ScrollReveal } from "@/components/amicro/scroll-reveal";
import { SectionLabel } from "@/components/ui/section-label";
import { cn } from "@/lib/utils";

interface SectionIntroProps {
  index: number;
  label: string;
  id: string;
  title: ReactNode;
  children?: ReactNode;
  className?: string;
}

export function SectionIntro({ index, label, id, title, children, className }: SectionIntroProps) {
  return (
    <ScrollReveal className={cn("max-w-3xl", className)}>
      <SectionLabel index={index}>{label}</SectionLabel>
      <h2 id={id} className="mt-4 text-[clamp(2rem,3.5vw+0.75rem,3.25rem)] font-medium leading-[1.05] tracking-[-0.03em] text-fg">
        {title}
      </h2>
      {children && <p className="mt-5 max-w-2xl text-base leading-relaxed text-fg-2 sm:text-lg">{children}</p>}
    </ScrollReveal>
  );
}
