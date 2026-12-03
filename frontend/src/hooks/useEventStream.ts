import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import type { EventRecord } from "../api/client";

const TRACKED_EVENTS = [
  "run_created",
  "materials_sourced",
  "question_generated",
  "question_approved",
  "doubao_waiting",
  "doubao_result_imported",
  "automated_review_completed",
  "ai_review_completed",
  "review_overridden",
  "review_confirmed",
  "feishu_upload_started",
  "feishu_upload_completed",
  "retry_created",
  "aidp_exported",
  "aidp_submitted",
  "error",
];

export function useEventStream(runId?: string) {
  const queryClient = useQueryClient();
  const [connected, setConnected] = useState(false);
  const [lastEvent, setLastEvent] = useState<EventRecord | null>(null);

  useEffect(() => {
    const url = runId
      ? `/api/v1/events/stream?run_id=${encodeURIComponent(runId)}`
      : "/api/v1/events/stream";
    const es = new EventSource(url);

    es.addEventListener("connected", () => {
      setConnected(true);
    });

    const onEvent = (evt: MessageEvent) => {
      try {
        const parsed = JSON.parse(evt.data) as EventRecord;
        setLastEvent(parsed);
        queryClient.invalidateQueries({ queryKey: ["dashboard"] });
        queryClient.invalidateQueries({ queryKey: ["runs"] });
        if (parsed.run_id) {
          queryClient.invalidateQueries({ queryKey: ["run", parsed.run_id] });
        }
      } catch {
        // ignore malformed frames
      }
    };

    for (const type of TRACKED_EVENTS) {
      es.addEventListener(type, onEvent as EventListener);
    }

    es.onerror = () => {
      setConnected(false);
    };

    return () => {
      es.close();
      setConnected(false);
    };
  }, [queryClient, runId]);

  return { connected, lastEvent };
}
