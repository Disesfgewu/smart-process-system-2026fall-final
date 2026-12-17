import { ToolStepItem } from "../api/chat";

type StepsMap = Record<string, ToolStepItem[]>;

/** Append a running step when the assistant starts a tool call. */
export function applyStepStarted(prev: StepsMap, key: string, data: Record<string, unknown>): StepsMap {
  return {
    ...prev,
    [key]: [
      ...(prev[key] ?? []),
      {
        display_name: String(data.display_name ?? ""),
        attempt_no: Number(data.attempt_no ?? 1),
        status: "running",
        duration_ms: null,
      },
    ],
  };
}

/** Replace the latest running/held step with the finished result. */
export function applyStepFinished(prev: StepsMap, key: string, data: Record<string, unknown>): StepsMap {
  const list = [...(prev[key] ?? [])];
  const revIdx = [...list].reverse().findIndex((s) => s.status === "running" || s.status === "held");
  const item: ToolStepItem = {
    call_id: data.call_id ? Number(data.call_id) : undefined,
    display_name: String(data.display_name ?? ""),
    attempt_no: Number(data.attempt_no ?? 1),
    status: (data.status as ToolStepItem["status"]) ?? "ok",
    summary: data.summary ? String(data.summary) : null,
    error_reason: data.error_reason ? String(data.error_reason) : null,
    fix_hint: data.fix_hint ? String(data.fix_hint) : null,
    duration_ms: data.duration_ms !== undefined ? Number(data.duration_ms) : null,
  };
  if (revIdx >= 0) {
    list[list.length - 1 - revIdx] = item;
  } else {
    list.push(item);
  }
  return { ...prev, [key]: list };
}

/** Mark the latest running step as waiting for approval. */
export function applyStepHeld(prev: StepsMap, key: string): StepsMap {
  const list = [...(prev[key] ?? [])];
  const revIdx = [...list].reverse().findIndex((s) => s.status === "running");
  if (revIdx >= 0) {
    list[list.length - 1 - revIdx] = { ...list[list.length - 1 - revIdx], status: "held" };
  }
  return { ...prev, [key]: list };
}
