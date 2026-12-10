// Adapted from amicro (MIT, (c) 2026 Syed Subhan Uddin; see ./LICENSE):
// https://github.com/Subhan-code/Amicro--Micro-transitions-
// ReliefSwarm: a terminal-style figure around real content; the title is the figcaption; window
// dots and cursor are decorative; the cursor blinks only on screen and never with reduced motion.
import { useRef, type ReactNode } from 'react';
import { motion, useInView, useReducedMotion } from 'motion/react';

interface MacTerminalProps {
  title: string;
  children: ReactNode;
  className?: string;
}

export function MacTerminal({ title, children, className = '' }: MacTerminalProps) {
  const ref = useRef<HTMLElement>(null);
  const inView = useInView(ref);
  const reduced = useReducedMotion();

  return (
    <figure ref={ref} className={`overflow-hidden rounded-xl border border-line-strong bg-surface ${className}`}>
      <div className="flex items-center gap-3 border-b border-line px-4 py-3">
        <span aria-hidden="true" className="flex gap-1.5">
          <span className="size-2.5 rounded-full border border-line-strong" />
          <span className="size-2.5 rounded-full border border-line-strong" />
          <span className="size-2.5 rounded-full border border-line-strong" />
        </span>
        <figcaption className="font-mono text-xs text-fg-3">{title}</figcaption>
      </div>
      <div className="p-4 font-mono text-[13px] leading-relaxed text-fg sm:p-5">
        {children}
        <div aria-hidden="true" className="mt-3 flex items-center text-fg-3">
          <span>~ %</span>
          <motion.span
            className="ml-1.5 inline-block h-4 w-2 bg-fg-2"
            animate={inView && !reduced ? { opacity: [1, 0, 1] } : { opacity: 1 }}
            transition={inView && !reduced ? { duration: 1.1, repeat: Infinity, ease: 'linear' } : { duration: 0 }}
          />
        </div>
      </div>
    </figure>
  );
}
