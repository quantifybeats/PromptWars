// Skip link, wordmark, primary navigation. Below md the links sit behind a disclosure button
// (aria-expanded; Escape closes it and returns focus to the button).
import { useEffect, useRef, useState } from "react";
import { Menu, X } from "lucide-react";
import { ButtonLink } from "@/components/ui/button-link";
import { Container } from "@/components/ui/container";
import { cn } from "@/lib/utils";

const LINKS = [
  { href: "#how", label: "How it works" },
  { href: "#agents", label: "Agents" },
  { href: "#safety", label: "Safety" },
  { href: "/console", label: "Console" },
];

export function Wordmark() {
  return (
    <a href="/" className="inline-flex min-h-11 items-center gap-2.5 text-[15px] font-medium tracking-tight text-fg no-underline">
      <svg aria-hidden="true" viewBox="0 0 20 20" className="size-5">
        <rect x="1" y="1" width="18" height="18" rx="4" className="fill-accent" />
        <path d="M6 10h8M10 6v8" className="stroke-on-accent" strokeWidth="2" strokeLinecap="round" />
      </svg>
      ReliefSwarm
    </a>
  );
}

export function SiteHeader() {
  const [open, setOpen] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      toggle.current?.focus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open]);

  return (
    <header className="sticky top-0 z-40 border-b border-line bg-bg/95 backdrop-blur">
      <a
        href="#main"
        className="sr-only rounded-md bg-accent px-4 py-3 text-on-accent focus:not-sr-only focus:absolute focus:left-4 focus:top-3 focus:z-50"
      >
        Skip to main content
      </a>
      <Container className="flex flex-wrap items-center gap-x-6 py-2">
        <Wordmark />
        <button
          ref={toggle}
          type="button"
          aria-expanded={open}
          aria-controls="primary-nav"
          onClick={() => setOpen((v) => !v)}
          className="ml-auto inline-flex size-11 items-center justify-center rounded-md border border-line-strong text-fg md:hidden"
        >
          {open ? <X aria-hidden="true" className="size-5" strokeWidth={1.5} /> : <Menu aria-hidden="true" className="size-5" strokeWidth={1.5} />}
          <span className="sr-only">Menu</span>
        </button>
        <nav
          id="primary-nav"
          aria-label="Primary"
          className={cn("w-full md:ml-auto md:flex md:w-auto md:items-center md:gap-6", open ? "block" : "hidden")}
        >
          <ul className="flex flex-col py-2 md:flex-row md:items-center md:gap-1 md:py-0">
            {LINKS.map((l) => (
              <li key={l.href}>
                <a
                  href={l.href}
                  onClick={() => setOpen(false)}
                  className="flex min-h-11 items-center rounded-md px-3 text-sm text-fg-2 no-underline hover:text-fg"
                >
                  {l.label}
                </a>
              </li>
            ))}
          </ul>
          <ButtonLink href="/console" className="mb-3 w-full md:mb-0 md:w-auto">
            Open console
          </ButtonLink>
        </nav>
      </Container>
    </header>
  );
}
