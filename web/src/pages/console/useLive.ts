// Live state: polling /api/state (ETag, visible + not paused only, backoff on 429), the two live
// regions (polite status, assertive hazard alert) and the visible activity log.
import { useEffect, useMemo, useRef, useState } from "react";
import { api, errorMessage } from "@/lib/api";
import { fmtTime } from "@/lib/format";
import type { StateSnapshot } from "@/lib/types";
import { describeChanges, NO_CHANGES, type TickReport } from "./changes";

const LOG_LIMIT = 20;
const MAX_POLL_MS = 60_000;

export interface LogEntry {
  id: number;
  at: string;
  text: string;
}

export interface RefreshOptions {
  tick?: TickReport | null;
  /** Said first in the polite region (the result of the operator's own action). */
  lead?: string;
  /** Orders the operator just acted on: not repeated as "new order" news. */
  ownOrders?: ReadonlySet<string>;
}

/** A repeat of the same text gets a zero-width space so screen readers announce it again. */
const speak = (prev: string, text: string): string => (text && prev === text ? `${text}​` : text);

export function useLive(pollMs: number) {
  const [snapshot, setSnapshot] = useState<StateSnapshot | null>(null);
  const [paused, setPaused] = useState(false);
  const [online, setOnline] = useState(true);
  const [updatedAt, setUpdatedAt] = useState("");
  const [refreshError, setRefreshError] = useState("");
  const [liveText, setLiveText] = useState("");
  const [alertText, setAlertText] = useState("");
  const [log, setLog] = useState<LogEntry[]>([]);
  const mainRef = useRef<HTMLElement>(null);
  const dismissRef = useRef<HTMLButtonElement>(null);

  const ctl = useMemo(() => {
    const base = Math.max(pollMs || 10_000, 1_000);
    const m = {
      state: null as StateSnapshot | null,
      etag: "",
      paused: false,
      online: true,
      delay: base, // doubled on 429 (cap 60 s), reset on success
      timer: 0,
      queue: Promise.resolve(),
      alertIds: null as Set<string> | null, // hazards behind the visible alert (null = no alert)
      seq: 0,
      stopped: false, // unmounted: no more timers
    };

    /** Visible, non-live log line. */
    function addLog(text: string) {
      const entry = { id: ++m.seq, at: new Date().toISOString(), text };
      setLog((prev) => [entry, ...prev].slice(0, LOG_LIMIT));
    }

    /** Polite region: short summaries. */
    function announce(text: string) {
      setLiveText((prev) => speak(prev, text));
      addLog(text);
    }

    /** Assertive: only hazards / holds on active routes; stays until dismissed or they end. */
    function alertHazard(text: string, hazardIds: string[] = []) {
      setAlertText((prev) => speak(prev, text));
      m.alertIds = text ? new Set(hazardIds) : null;
      if (text) addLog(text);
    }

    function dismissAlert() {
      // Never strand focus on the button that is about to be hidden.
      if (document.activeElement === dismissRef.current) mainRef.current?.focus();
      alertHazard("");
    }

    async function load({ tick = null, lead = "", ownOrders = new Set<string>() }: RefreshOptions) {
      const res = await api<StateSnapshot>("/api/state", {
        headers: m.etag ? { "If-None-Match": m.etag } : {},
      });
      const unchanged = res.status === 304 && m.state !== null;
      m.delay = res.status === 429 ? Math.min(m.delay * 2, MAX_POLL_MS) : res.ok || unchanged ? base : m.delay;
      if (!unchanged && (!res.ok || !res.data)) {
        setRefreshError(`Could not refresh: ${errorMessage(res)}`);
        const lost = m.online ? `Live updates interrupted: ${errorMessage(res)}` : "";
        m.online = false;
        setOnline(false);
        if (lead || lost) announce([lead, lost].filter(Boolean).join(" "));
        return;
      }
      const recovered = m.online ? "" : "Live updates restored.";
      m.online = true;
      setOnline(true);
      const next = unchanged ? (m.state as StateSnapshot) : (res.data as StateSnapshot);
      if (!unchanged) m.etag = res.headers?.get("ETag") ?? "";
      const { polite, urgent, hazardIds } = m.state ? describeChanges(m.state, next, tick, ownOrders) : NO_CHANGES;
      m.state = next;
      // One commit: the tables (e.g. new Approve buttons) exist when the summary is read.
      setSnapshot(next);
      setRefreshError("");
      setUpdatedAt(`Last updated ${fmtTime(new Date().toISOString())}${next.now ? `, scenario time ${fmtTime(next.now)}` : ""}.`);
      if (urgent.length) alertHazard(`Hazard alert: ${urgent.join(" ")}`, hazardIds);
      else if (m.alertIds?.size && !next.hazards.some((h) => m.alertIds?.has(h.id))) dismissAlert();
      const text = [lead, recovered, ...polite].filter(Boolean).join(" ");
      if (text) announce(text);
    }

    /** Fetch, render, announce. Queued, so a snapshot is never older than the action before it. */
    function refresh(opts: RefreshOptions = {}): Promise<void> {
      m.queue = m.queue.then(() => load(opts)).catch((err: unknown) => console.error("refresh failed", err));
      return m.queue;
    }

    /** Poll only while the page is visible and live updates are on. */
    function schedule() {
      window.clearTimeout(m.timer);
      if (!m.stopped && !m.paused && document.visibilityState === "visible") {
        m.timer = window.setTimeout(() => void refresh().then(schedule), m.delay);
      }
    }

    function togglePause() {
      m.paused = !m.paused;
      setPaused(m.paused);
      setRefreshError("");
      if (m.paused) {
        window.clearTimeout(m.timer);
        announce("Live updates paused.");
      } else {
        void refresh({ lead: "Live updates resumed." }).then(schedule);
      }
    }

    function onVisibility() {
      if (document.visibilityState === "visible" && !m.paused) void refresh().then(schedule);
      else window.clearTimeout(m.timer);
    }

    const current = () => m.state;
    return { announce, addLog, alertHazard, dismissAlert, refresh, schedule, togglePause, onVisibility, current, m };
  }, [pollMs]);

  useEffect(() => {
    ctl.m.stopped = false;
    void ctl.refresh().then(ctl.schedule);
    document.addEventListener("visibilitychange", ctl.onVisibility);
    return () => {
      document.removeEventListener("visibilitychange", ctl.onVisibility);
      ctl.m.stopped = true;
      window.clearTimeout(ctl.m.timer);
    };
  }, [ctl]);

  const lastUpdated =
    refreshError ||
    (updatedAt ? `${updatedAt} ${paused ? "Live updates paused." : "Live updates on."}` : "Loading current state…");

  return { ctl, snapshot, paused, online, lastUpdated, liveText, alertText, log, mainRef, dismissRef };
}

export type Live = ReturnType<typeof useLive>;
