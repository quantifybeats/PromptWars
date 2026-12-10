// Small presentational pieces shared by the console panels. Colours come only from the theme
// tokens in src/styles.css (contrast-checked in both schemes).
import type { ReactNode } from "react";
import { statusLabel } from "@/lib/format";
import { cn } from "@/lib/utils";

const DOT: Record<ReturnType<typeof statusLabel>[1], string> = {
  ok: "bg-ok",
  info: "bg-accent-ink",
  warn: "bg-warn",
  danger: "bg-danger",
  neutral: "bg-fg-3",
};

/** Status = a word plus a small dot; the dot only repeats the word (1.4.1). */
export function Status({ code }: { code: string }) {
  const [text, tone] = statusLabel(code);
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-[13px] text-fg">
      <span aria-hidden="true" className={cn("size-1.5 shrink-0 rounded-full", DOT[tone])} />
      {text}
    </span>
  );
}

/** An identifier (order, truck, depot, hazard) as a mono plate. */
export function Plate({ children }: { children: ReactNode }) {
  return (
    <span className="inline-block whitespace-nowrap rounded-[5px] border border-line-strong bg-raised px-1.5 py-px font-mono text-[12px] leading-5 text-fg">
      {children}
    </span>
  );
}

/** Small mono label above a heading: "01 / request". */
export function Eyebrow({ children }: { children: ReactNode }) {
  return <p className="m-0 font-mono text-[12px] text-fg-3">{children}</p>;
}

type Variant = "primary" | "secondary" | "danger";
const VARIANT: Record<Variant, string> = {
  primary: "border-accent bg-accent text-on-accent hover:bg-accent/90",
  secondary: "border-control bg-raised text-fg hover:border-fg-3",
  danger: "border-danger bg-transparent text-danger hover:bg-danger-bg",
};

/** Button classes. aria-disabled (not disabled) keeps focus in place while work is in flight. */
export function btn(variant: Variant = "secondary", size: "md" | "sm" = "md"): string {
  return cn(
    "inline-flex cursor-pointer items-center justify-center gap-2 rounded-md border font-medium transition-colors",
    "aria-disabled:cursor-wait",
    size === "md" ? "h-9 px-3.5 text-sm" : "h-8 px-2.5 text-[13px]",
    VARIANT[variant],
  );
}

export const inputCls =
  "block w-full rounded-md border border-control bg-bg px-3 py-2 text-sm text-fg placeholder:text-fg-3 " +
  "aria-invalid:border-danger aria-invalid:border-2";

export const panelCls = "min-w-0 rounded-xl border border-line bg-surface p-5 sm:p-6";

export const hintCls = "m-0 text-[13px] leading-5 text-fg-2";
