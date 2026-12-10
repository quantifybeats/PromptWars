// Adapted from amicro (MIT, (c) 2026 Syed Subhan Uddin; see ./LICENSE):
// https://github.com/Subhan-code/Amicro--Micro-transitions-
// ReliefSwarm: shown only while a real request is in flight, next to visible "Submitting…" text,
// so it is decorative (aria-hidden). Theme tokens; still dots under reduced motion.
import { motion, useReducedMotion } from 'motion/react';
import { cn } from '@/lib/utils';

export const TypingIndicator = ({ className }: { className?: string }) => {
  const still = useReducedMotion();
  return (
    <span aria-hidden="true" className={cn('inline-flex items-center gap-1 rounded-full bg-raised px-2 py-1.5', className)}>
      {[0, 1, 2].map((i) => (
        <motion.span
          key={i}
          className="block size-1.5 rounded-full bg-fg-2"
          animate={still ? undefined : { y: [0, -3, 0] }}
          transition={{ duration: 0.6, repeat: Infinity, delay: i * 0.15, ease: 'easeInOut' }}
        />
      ))}
    </span>
  );
};
