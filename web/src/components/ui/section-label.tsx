// Small mono eyebrow, optionally numbered: "01 / How it works".
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

interface SectionLabelProps {
  index?: number;
  children: ReactNode;
  className?: string;
}

export function SectionLabel({ index, children, className }: SectionLabelProps) {
  return (
    <p className={cn("font-mono text-xs text-fg-3", className)}>
      {index !== undefined && <span>{String(index).padStart(2, "0")} / </span>}
      {children}
    </p>
  );
}
