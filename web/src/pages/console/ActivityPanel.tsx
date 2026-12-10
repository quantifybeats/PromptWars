// Activity column: the polite live region, simulation / pause controls, the operator token, the
// latest dispatch explanation + real agent trace, and the visible (non-live) event log.
import type { Ref } from "react";
import { AiReasoningTrace } from "@/components/amicro/ai-reasoning-trace";
import { AiResponseStream } from "@/components/amicro/ai-response-stream";
import { PulseDot } from "@/components/amicro/pulse-dot";
import type { PageConfig } from "@/lib/config";
import { fmtTime } from "@/lib/format";
import type { DispatchResult } from "@/lib/types";
import { cn } from "@/lib/utils";
import { btn, Eyebrow, hintCls, inputCls, panelCls } from "./ui";
import type { LogEntry } from "./useLive";

interface Props {
  cfg: PageConfig;
  liveText: string;
  lastUpdated: string;
  live: boolean; // polling on and the last poll succeeded
  paused: boolean;
  onTogglePause: () => void;
  tickBusy: boolean;
  onTick: () => void;
  tokenRef: Ref<HTMLInputElement>;
  result: DispatchResult | null;
  log: LogEntry[];
}

export function ActivityPanel({ cfg, liveText, lastUpdated, live, paused, onTogglePause, tickBusy, onTick, tokenRef, result, log }: Props) {
  return (
    <section aria-labelledby="activity-heading" className={cn(panelCls, "flex flex-col gap-4")}>
      <div>
        <Eyebrow>02 / activity</Eyebrow>
        <h2 id="activity-heading" tabIndex={-1} className="mt-1 mb-0 text-xl font-medium tracking-tight">
          Activity
        </h2>
      </div>

      <p
        id="live-status"
        role="status"
        aria-live="polite"
        aria-atomic="true"
        className={cn("m-0 text-sm text-fg", liveText && "rounded-lg border border-line bg-bg px-3.5 py-2.5")}
      >
        {liveText}
      </p>

      <div className="flex flex-wrap gap-2">
        {cfg.simulationMode && (
          <button type="button" id="tick-btn" className={btn()} aria-disabled={tickBusy || undefined} onClick={onTick}>
            Advance simulation
          </button>
        )}
        {/* Fixed name; the state is aria-pressed, a visible "— paused" marker and the line below. */}
        <button type="button" id="pause-btn" className={btn()} aria-pressed={paused} onClick={onTogglePause}>
          Pause live updates
        </button>
      </div>

      {cfg.operatorTokenRequired && (
        <div>
          <label htmlFor="f-token" className="mb-1.5 block text-[13px] font-medium">
            Operator token (needed to approve or reject)
          </label>
          {/* Kept in memory only and sent as the X-Operator-Token header. */}
          <input id="f-token" ref={tokenRef} type="password" autoComplete="current-password" spellCheck={false} className={inputCls} />
        </div>
      )}

      <div className="flex items-center gap-2.5">
        <PulseDot active={live} />
        <p id="last-updated" className={hintCls}>
          {lastUpdated}
        </p>
      </div>

      <div id="rationale" hidden={!result} className="flex flex-col gap-3">
        {result && (
          <>
            <AiResponseStream
              text={result.rationale}
              source={result.rationale_source}
              footer={
                <p className={hintCls}>
                  Explanation only. Decide using the status, route and reason in the Dispatch orders table.{" "}
                  <span className="font-mono text-[12px] text-fg-2">
                    LLM calls: {result.llm_calls} of {cfg.maxLlmCallsPerRequest} allowed.
                  </span>
                </p>
              }
            />
            {result.agent_trace.length > 0 && <AiReasoningTrace steps={result.agent_trace} title="Agent trace" />}
          </>
        )}
      </div>

      <div>
        <h3 className="m-0 mb-2 text-sm font-medium">Recent events</h3>
        <ol id="activity-log" className="m-0 list-none space-y-1.5 p-0 text-[13px] text-fg-2">
          {log.map((entry) => (
            <li key={entry.id} className="flex gap-2.5">
              <time dateTime={entry.at} className="shrink-0 font-mono text-[12px] leading-5 text-fg-3">
                {fmtTime(entry.at)}
              </time>
              <span className="min-w-0 leading-5 text-fg">{entry.text}</span>
            </li>
          ))}
          {log.length === 0 && <li className="text-fg-2">Nothing yet.</li>}
        </ol>
      </div>
    </section>
  );
}
