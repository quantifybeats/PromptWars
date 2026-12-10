// Adapted from amicro (MIT, (c) 2026 Syed Subhan Uddin; see ./LICENSE):
// https://github.com/Subhan-code/Amicro--Micro-transitions-
// ReliefSwarm: loading placeholder before the first /api/state. Decorative (aria-hidden; the
// caller provides a text status). Theme tokens; the shimmer stops under reduced motion.
import { motion, useReducedMotion } from 'motion/react';
import { cn } from '@/lib/utils';

export function Skeleton({ className }: { className?: string }) {
  const still = useReducedMotion();
  return (
    <span aria-hidden="true" className={cn('relative block overflow-hidden rounded-md bg-raised', className)}>
      {!still && (
        <motion.span
          className="absolute inset-0 block w-[80%] bg-linear-to-r from-transparent via-fg/6 to-transparent"
          initial={{ x: '-150%' }}
          animate={{ x: '150%' }}
          transition={{ repeat: Infinity, duration: 1.6, ease: 'easeInOut' }}
        />
      )}
    </span>
  );
}
