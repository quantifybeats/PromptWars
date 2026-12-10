// Adapted from amicro (MIT, (c) 2026 Syed Subhan Uddin; see ./LICENSE):
// https://github.com/Subhan-code/Amicro--Micro-transitions-
// ReliefSwarm: no demo chips; each chip is a real action named by the caller. A labelled group
// of plain buttons, theme tokens only, no haptics/sound; motion/react honours reduced motion.
import type { ReactNode } from 'react';
import { motion } from 'motion/react';
import { cn } from '@/lib/utils';

export interface PromptChip {
  id: string;
  label: string;
  icon?: ReactNode;
}

export interface AiPromptChipsProps {
  /** Accessible name of the group, e.g. "Example requests". */
  label: string;
  chips: PromptChip[];
  onSelect: (id: string) => void;
  className?: string;
}

export function AiPromptChips({ label, chips, onSelect, className }: AiPromptChipsProps) {
  return (
    <div role="group" aria-label={label} className={cn('flex flex-wrap gap-2', className)}>
      {chips.map((chip) => (
        <motion.button
          key={chip.id}
          type="button"
          whileTap={{ scale: 0.97 }}
          onClick={() => onSelect(chip.id)}
          className="inline-flex min-h-8 cursor-pointer items-center gap-1.5 rounded-full border border-control bg-raised px-3 py-1 text-[13px] text-fg transition-colors hover:border-fg-3"
        >
          {chip.icon && (
            <span aria-hidden="true" className="text-fg-2">
              {chip.icon}
            </span>
          )}
          {chip.label}
        </motion.button>
      ))}
    </div>
  );
}
