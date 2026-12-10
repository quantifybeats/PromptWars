// Polls GET /api/state for the landing preview: at most every `pollMs`, only while the tab is
// visible (an immediate refresh when it becomes visible again), and with If-None-Match so an
// unchanged snapshot costs a 304 and no re-render.
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { StateSnapshot } from "@/lib/types";

export type LiveState =
  | { status: "loading" }
  | { status: "error" }
  | { status: "loaded"; data: StateSnapshot };

export function useLiveState(pollMs: number): LiveState {
  const [live, setLive] = useState<LiveState>({ status: "loading" });

  useEffect(() => {
    let timer: number | undefined;
    let etag = "";
    let inFlight = false;
    let stopped = false;

    const schedule = () => {
      window.clearTimeout(timer);
      if (!stopped && document.visibilityState === "visible") timer = window.setTimeout(load, pollMs);
    };

    async function load() {
      if (inFlight) return;
      inFlight = true;
      const res = await api<StateSnapshot>("/api/state", { headers: etag ? { "If-None-Match": etag } : {} });
      inFlight = false;
      if (stopped) return;
      if (res.ok && res.data) {
        etag = res.headers?.get("ETag") ?? "";
        setLive({ status: "loaded", data: res.data });
      } else if (res.status !== 304) {
        // Keep showing the last good snapshot; only an empty preview turns into the error note.
        setLive((prev) => (prev.status === "loaded" ? prev : { status: "error" }));
      }
      schedule();
    }

    const onVisibility = () => {
      if (document.visibilityState === "visible") void load();
      else window.clearTimeout(timer);
    };

    void load();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [pollMs]);

  return live;
}
