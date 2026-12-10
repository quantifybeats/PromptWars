// Link styled as a button. Navigation is always a link (it goes somewhere); 44px tall (2.5.8).
import type { AnchorHTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/utils";

type Variant = "primary" | "secondary";

const VARIANTS: Record<Variant, string> = {
  primary: "bg-accent text-on-accent hover:brightness-90", // darker on hover: contrast only rises
  secondary: "border border-line-strong text-fg hover:bg-raised",
};

interface ButtonLinkProps extends AnchorHTMLAttributes<HTMLAnchorElement> {
  href: string;
  variant?: Variant;
  children: ReactNode;
}

export function ButtonLink({ variant = "primary", className, children, ...rest }: ButtonLinkProps) {
  return (
    <a
      {...rest}
      className={cn(
        "inline-flex min-h-11 items-center justify-center gap-2 rounded-md px-5 text-sm font-medium no-underline transition-[color,background-color,filter]",
        VARIANTS[variant],
        className,
      )}
    >
      {children}
    </a>
  );
}
