// Adapted from amicro (MIT, (c) 2026 Syed Subhan Uddin; see ./LICENSE):
// https://github.com/Subhan-code/Amicro--Micro-transitions-
// ReliefSwarm: a live-updates indicator. It pulses only while `active` (polling on and the last
// poll succeeded) and never under reduced motion. Decorative: the adjacent text states it.
import { motion, useReducedMotion } from 'motion/react';
import { cn } from '@/lib/utils';

export interface PulseDotProps {
  active?: boolean;
  /** Dot colour class when active / inactive (theme tokens). */
  activeClass?: string;
  idleClass?: string;
  className?: string;
}

export const PulseDot = ({ active = true, activeClass = 'bg-ok', idleClass = 'bg-fg-3', className }: PulseDotProps) => {
  const still = useReducedMotion();
  const colour = active ? activeClass : idleClass;
  return (
    <span aria-hidden="true" className={cn('relative inline-flex size-2.5 items-center justify-center', className)}>
      {active && !still && (
        <motion.span
          className={cn('absolute inset-0 rounded-full', colour)}
          animate={{ scale: [1, 2.4], opacity: [0.6, 0] }}
          transition={{ duration: 1.6, repeat: Infinity, ease: 'easeOut' }}
        />
      )}
      <span className={cn('relative size-2 rounded-full', colour)} />
    </span>
  );
};
