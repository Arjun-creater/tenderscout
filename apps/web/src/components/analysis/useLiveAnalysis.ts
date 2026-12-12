"use client";

/**
 * Keeps an analysis up to date while its agents work, over Server-Sent Events
 * (GET /analyses/{id}/events). SSE rather than WebSockets: updates only flow
 * one way (server → browser), and EventSource reconnects by itself, resending
 * the last event id so nothing is missed.
 *
 * Events: "status" when a run starts (with `step` when it first downloads the
 * tender PDF), "node" when a graph step finishes, "qa_answer" when a question is
 * answered, and "awaiting_decision" / "completed" / "failed" when a run
 * settles. A fresh stream replays the analysis's earlier events too, so a
 * settle event may be an old one: on each, re-read the analysis and stop only
 * if it really has settled.
 */
import { useEffect, useState } from "react";
import { getAnalysis } from "@/lib/api/actions";
import { API_BASE } from "@/lib/api/browser";
import type { AnalysisView } from "@/lib/api/types";
import { isLive, phase } from "@/lib/analysis";

const SETTLE_EVENTS = ["awaiting_decision", "completed", "failed"] as const;

export type Connection = "idle" | "connecting" | "open" | "reconnecting";

export function useLiveAnalysis(initial: AnalysisView) {
  const [analysis, setAnalysis] = useState(initial);
  const [seen, setSeen] = useState<ReadonlySet<string>>(() => new Set());
  // Steps announced as started (the PDF download, which runs before the graph).
  const [started, setStarted] = useState<ReadonlySet<string>>(() => new Set());
  const [connection, setConnection] = useState<Connection>("idle");
  const live = isLive(phase(analysis));
  const id = analysis.id;

  useEffect(() => {
    if (!live) return;
    let stopped = false;
    const source = new EventSource(`${API_BASE}/analyses/${id}/events`);

    const refresh = async () => {
      try {
        const fresh = await getAnalysis(id);
        if (!stopped) setAnalysis(fresh); // settled → `live` turns false → cleanup closes the stream
      } catch {
        // The API blinked; the stream (or its reconnect) brings the next event.
      }
    };

    source.onopen = () => setConnection("open");
    source.onerror = () => setConnection("reconnecting");
    source.addEventListener("node", (e) => {
      const { node } = JSON.parse((e as MessageEvent<string>).data) as { node: string };
      setSeen((prev) => new Set(prev).add(node));
    });
    source.addEventListener("status", (e) => {
      const { step } = JSON.parse((e as MessageEvent<string>).data) as { step?: string };
      if (step) setStarted((prev) => new Set(prev).add(step));
    });
    source.addEventListener("qa_answer", () => void refresh());
    for (const name of SETTLE_EVENTS) source.addEventListener(name, () => void refresh());

    return () => {
      stopped = true;
      source.close();
      setConnection("idle");
    };
  }, [id, live]);

  return { analysis, setAnalysis, seen, started, connection: live ? connection : "idle" };
}
