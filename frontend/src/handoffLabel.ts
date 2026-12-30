import type { GraphHandoff } from "./api";

export function handoffLabel(handoff: Pick<GraphHandoff, "handoff_id" | "payload">): string {
  const payload = handoff.payload;
  if (payload && typeof payload === "object" && !Array.isArray(payload)) {
    const fields = payload as Record<string, unknown>;
    for (const value of [fields.title, fields.subject]) {
      if (typeof value === "string" && value.trim()) return value.trim();
    }
  }
  // Agents often write the work as plain text.
  const line = typeof payload === "string" ? payload.trim().split("\n")[0].trim() : "";
  return line ? (line.length > 120 ? line.slice(0, 119) + "…" : line) : handoff.handoff_id;
}
