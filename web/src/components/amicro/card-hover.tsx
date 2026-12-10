// Adapted from amicro (MIT, (c) 2026 Syed Subhan Uddin; see ./LICENSE):
// https://github.com/Subhan-code/Amicro--Micro-transitions-
// ReliefSwarm: a semantic list of cards (not fake links); theme tokens; the sliding highlight is
// a decorative pointer effect scoped to this grid; content comes only from props.
import { useId, useState, type ReactNode } from 'react';
import { motion, AnimatePresence } from 'motion/react';

export interface CardHoverItem {
  id: string;
  title: string;
  description: string;
  /** Decorative icon (rendered aria-hidden). */
  icon?: ReactNode;
  /** Short mono line under the title, e.g. what the service does here. */
  meta?: string;
}

interface CardHoverProps {
  items: CardHoverItem[];
  className?: string;
}

export function CardHover({ items, className = '' }: CardHoverProps) {
  const [hovered, setHovered] = useState<number | null>(null);
  const layoutId = useId();

  return (
    <ul className={`grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3 ${className}`}>
      {items.map((item, idx) => (
        <li
          key={item.id}
          className="relative p-1"
          onMouseEnter={() => setHovered(idx)}
          onMouseLeave={() => setHovered(null)}
        >
          <AnimatePresence>
            {hovered === idx && (
              <motion.span
                aria-hidden="true"
                className="absolute inset-0 block rounded-xl bg-raised"
                layoutId={layoutId}
                initial={{ opacity: 0 }}
                animate={{ opacity: 1, transition: { duration: 0.15 } }}
                exit={{ opacity: 0, transition: { duration: 0.15, delay: 0.1 } }}
              />
            )}
          </AnimatePresence>
          <div className="relative h-full rounded-lg border border-line bg-surface p-5">
            {item.icon && (
              <span aria-hidden="true" className="mb-6 flex size-9 items-center justify-center rounded-md border border-line text-fg-2">
                {item.icon}
              </span>
            )}
            <h3 className="text-base font-medium text-fg">{item.title}</h3>
            {item.meta && <p className="mt-1 font-mono text-xs text-fg-3">{item.meta}</p>}
            <p className="mt-3 text-sm leading-relaxed text-fg-2">{item.description}</p>
          </div>
        </li>
      ))}
    </ul>
  );
}
