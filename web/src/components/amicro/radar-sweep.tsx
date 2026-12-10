// Adapted from amicro (MIT, (c) 2026 Syed Subhan Uddin; see ./LICENSE):
// https://github.com/Subhan-code/Amicro--Micro-transitions-
// ReliefSwarm: decorative (aria-hidden; pair it with text), theme tokens, optional blips from real
// data, and the sweep only turns while on screen and never with reduced motion.
import { useRef } from 'react';
import { motion, useInView, useReducedMotion } from 'motion/react';

export interface RadarBlip {
  id: string;
  /** Position in the unit square (0..1, origin top-left). */
  x: number;
  y: number;
}

interface RadarSweepProps {
  blips?: RadarBlip[];
  className?: string;
}

const SWEEP =
  'conic-gradient(from 0deg, transparent 72%, color-mix(in srgb, var(--accent-ink) 6%, transparent) 80%, ' +
  'color-mix(in srgb, var(--accent-ink) 22%, transparent) 93%, color-mix(in srgb, var(--accent-ink) 55%, transparent) 100%)';

export function RadarSweep({ blips = [], className = '' }: RadarSweepProps) {
  const ref = useRef<HTMLDivElement>(null);
  const inView = useInView(ref);
  const reduced = useReducedMotion();
  const spinning = inView && !reduced;

  return (
    <div
      ref={ref}
      aria-hidden="true"
      className={`relative flex aspect-square items-center justify-center overflow-hidden rounded-full border border-line-strong ${className}`}
    >
      <div className="absolute inset-[16.6%] rounded-full border border-line" />
      <div className="absolute inset-[33.3%] rounded-full border border-line" />
      <div className="absolute inset-x-0 top-1/2 h-px bg-line" />
      <div className="absolute inset-y-0 left-1/2 w-px bg-line" />
      <motion.div
        className="absolute inset-0"
        style={{ background: SWEEP }}
        initial={{ rotate: 45 }}
        animate={spinning ? { rotate: [45, 405] } : { rotate: 45 }}
        transition={spinning ? { duration: 4, repeat: Infinity, ease: 'linear' } : { duration: 0 }}
      />
      {blips.map((b) => (
        <span
          key={b.id}
          className="absolute size-2.5 -translate-x-1/2 -translate-y-1/2 rotate-45 bg-danger"
          style={{ left: `${b.x * 100}%`, top: `${b.y * 100}%` }}
        />
      ))}
      <div className="absolute size-1.5 rounded-full bg-fg" />
    </div>
  );
}
