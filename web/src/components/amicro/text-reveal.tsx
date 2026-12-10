// Adapted from amicro (MIT, (c) 2026 Syed Subhan Uddin; see ./LICENSE):
// https://github.com/Subhan-code/Amicro--Micro-transitions-
// ReliefSwarm: phrasing content only (usable inside a heading); the accessible text is the plain
// string, the masked lines are aria-hidden; reveals on mount; static with reduced motion.
import { motion, useReducedMotion, type Variants } from 'motion/react';

interface TextRevealProps {
  /** Lines separated by "\n"; read as one sentence by assistive tech. */
  text: string;
  duration?: number;
  staggerDelay?: number;
  delay?: number;
  className?: string;
}

export function TextReveal({ text, duration = 0.8, staggerDelay = 0.12, delay = 0, className = '' }: TextRevealProps) {
  const reduced = useReducedMotion();
  const lines = text.split('\n');

  const container: Variants = { hidden: {}, visible: { transition: { staggerChildren: staggerDelay, delayChildren: delay } } };
  const line: Variants = {
    hidden: { y: '105%' },
    visible: { y: 0, transition: { duration, ease: [0.16, 1, 0.3, 1] } },
  };

  return (
    <span className={`block ${className}`}>
      <span className="sr-only">{lines.join(' ')}</span>
      <motion.span
        aria-hidden="true"
        className="block"
        variants={container}
        initial={reduced ? false : 'hidden'}
        animate="visible"
      >
        {lines.map((content, index) => (
          // Bottom padding keeps descenders inside the mask.
          <span key={index} className="block overflow-hidden pb-[0.08em]">
            <motion.span variants={line} className="block">
              {content}
            </motion.span>
          </span>
        ))}
      </motion.span>
    </span>
  );
}
