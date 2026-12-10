// Adapted from amicro (MIT, (c) 2026 Syed Subhan Uddin; see ./LICENSE):
// https://github.com/Subhan-code/Amicro--Micro-transitions-
// ReliefSwarm: shows the REAL agent_trace of a dispatch (each ADK workflow step's author and
// output summary). No fake timer, no simulated streaming, no haptics/sound. The disclosure is a
// heading button with aria-expanded/aria-controls; text is rendered as plain text only.
import { useId, useState } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { Check, ChevronDown, Copy, Workflow } from 'lucide-react';
import { cn } from '@/lib/utils';

export interface TraceStep {
  author: string;
  output: string;
}

export interface AiReasoningTraceProps {
  steps: TraceStep[];
  title?: string;
  defaultOpen?: boolean;
  className?: string;
}

export function AiReasoningTrace({ steps, title = 'Agent trace', defaultOpen = true, className }: AiReasoningTraceProps) {
  const [isOpen, setIsOpen] = useState(defaultOpen);
  const [copied, setCopied] = useState<'' | 'Copied' | 'Copy failed'>('');
  const listId = useId();
  const still = useReducedMotion();

  const copyTrace = () => {
    const text = steps.map((s, i) => `${i + 1}. ${s.author}: ${s.output}`).join('\n');
    navigator.clipboard
      .writeText(text)
      .then(() => setCopied('Copied'), () => setCopied('Copy failed'))
      .finally(() => window.setTimeout(() => setCopied(''), 2000));
  };

  return (
    <div className={cn('rounded-lg border border-line bg-bg', className)}>
      <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5">
        <h3 className="m-0 text-sm font-medium">
          <button
            type="button"
            aria-expanded={isOpen}
            aria-controls={listId}
            onClick={() => setIsOpen((open) => !open)}
            className="inline-flex cursor-pointer items-center gap-2 rounded-md border-0 bg-transparent p-1 text-fg"
          >
            <Workflow aria-hidden="true" className="size-4 text-accent-ink" />
            <span>{title}</span>
            <span className="font-mono text-[12px] font-normal text-fg-2">
              {steps.length} step{steps.length === 1 ? '' : 's'}
            </span>
            <ChevronDown
              aria-hidden="true"
              className={cn('size-4 text-fg-2 transition-transform duration-200', isOpen && 'rotate-180')}
            />
          </button>
        </h3>
        <span className="inline-flex items-center gap-2">
          <span aria-live="polite" className="text-[12px] text-fg-2">
            {copied}
          </span>
          <button
            type="button"
            onClick={copyTrace}
            className="inline-flex min-h-8 cursor-pointer items-center gap-1.5 rounded-md border border-control bg-raised px-2.5 text-[12px] text-fg hover:border-fg-3"
          >
            {copied === 'Copied' ? <Check aria-hidden="true" className="size-3.5 text-ok" /> : <Copy aria-hidden="true" className="size-3.5" />}
            Copy trace
          </button>
        </span>
      </div>

      <AnimatePresence initial={false}>
        {isOpen && (
          <motion.div
            key="steps"
            // Height only (text never sits at partial contrast); instant under reduced motion.
            initial={{ height: 0 }}
            animate={{ height: 'auto' }}
            exit={{ height: 0 }}
            transition={{ duration: still ? 0 : 0.22, ease: [0.16, 1, 0.3, 1] }}
            className="overflow-hidden"
          >
            <ol id={listId} className="m-0 list-none space-y-2.5 border-t border-line p-3.5">
              {steps.map((step, idx) => (
                <li key={`${idx}-${step.author}`} className="flex items-start gap-2.5 text-[13px] leading-relaxed">
                  <span aria-hidden="true" className="w-5 shrink-0 pt-px text-right font-mono text-[12px] text-fg-3">
                    {idx + 1}
                  </span>
                  <span className="min-w-0">
                    <span className="font-mono text-[12px] text-accent-ink">{step.author}</span>
                    <span className="block break-words font-mono text-[12px] text-fg-2">{step.output}</span>
                  </span>
                </li>
              ))}
            </ol>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
