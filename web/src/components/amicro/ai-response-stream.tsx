// Adapted from amicro (MIT, (c) 2026 Syed Subhan Uddin; see ./LICENSE):
// https://github.com/Subhan-code/Amicro--Micro-transitions-
// ReliefSwarm: shows the latest dispatch rationale as plain text, labelled by where it came from
// ("AI-generated summary" for Gemini, "Template explanation" for the deterministic fallback).
// The demo code panel, branch switcher, votes and regenerate were fake actions and are removed.
import type { ReactNode } from 'react';
import { Sparkles, FileText } from 'lucide-react';
import { cn } from '@/lib/utils';

export interface AiResponseStreamProps {
  text: string;
  source: 'llm' | 'template';
  /** Heading for the block. */
  title?: string;
  /** Small print under the text (e.g. how to use the explanation, LLM call count). */
  footer?: ReactNode;
  className?: string;
}

export function AiResponseStream({ text, source, title = 'Latest dispatch explanation', footer, className }: AiResponseStreamProps) {
  const ai = source === 'llm';
  return (
    <div className={cn('rounded-lg border border-line bg-bg', className)}>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3.5 py-2.5">
        <h3 className="m-0 text-sm font-medium">{title}</h3>
        <p
          id="rationale-source"
          className="m-0 inline-flex items-center gap-1.5 rounded-full border border-line-strong px-2 py-0.5 text-[12px] text-fg"
        >
          {ai ? <Sparkles aria-hidden="true" className="size-3.5 text-accent-ink" /> : <FileText aria-hidden="true" className="size-3.5 text-fg-2" />}
          {ai ? 'AI-generated summary' : 'Template explanation'}
        </p>
      </div>
      {/* No fade: text is never shown at partial contrast. */}
      <p id="rationale-text" className="m-0 px-3.5 py-3 text-[14px] leading-relaxed text-fg">
        {text}
      </p>
      {footer && <div className="border-t border-line px-3.5 py-2.5">{footer}</div>}
    </div>
  );
}
