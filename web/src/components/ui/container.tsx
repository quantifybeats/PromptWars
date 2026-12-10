// Page column: one max width and gutter for every section, with the hairline rails on wide screens.
import type { HTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export function Container({ className, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return <div {...rest} className={cn("mx-auto w-full max-w-6xl px-5 sm:px-8 lg:px-12", className)} />;
}
