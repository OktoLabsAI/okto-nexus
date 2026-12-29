import { useState } from "react";
import { CircleAlert } from "lucide-react";
import type { RuntimeFailure } from "../api";

// A message that an agent's runtime did not finish: cause, repair and the two
// ways out of it. "Send again" creates a new message; Nexus never replays one.
export function DeliveryFailure({ agentId, failure, onSendAgain, onDismiss }: {
  agentId: string;
  failure: RuntimeFailure;
  onSendAgain: () => Promise<void>;
  onDismiss: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const button = "rounded-md border border-red-300 bg-white px-2 py-1 text-xs font-medium text-red-800 hover:bg-red-100 disabled:opacity-50 dark:border-red-700 dark:bg-surface-900 dark:text-red-200 dark:hover:bg-red-950";
  return (
    <div role="alert" data-testid="meta-harness-delivery-failure"
      className="mt-2 rounded-lg border border-red-300 bg-red-50 p-3 text-xs text-red-900 dark:border-red-800 dark:bg-red-950 dark:text-red-100">
      <p className="flex items-center gap-1.5 font-semibold">
        <CircleAlert size={13} aria-hidden="true" />
        {failure.may_have_run ? `Failed on ${agentId}` : `Not delivered to ${agentId}`}
      </p>
      <p className="mt-1">{failure.reason}</p>
      <p className="mt-1">{failure.repair}</p>
      {error && <p className="mt-1 font-medium">{error}</p>}
      <div className="mt-2 flex gap-2">
        <button type="button" className={button} disabled={busy} onClick={() => void run(onSendAgain)}>Send again</button>
        <button type="button" className={button} disabled={busy} onClick={() => void run(onDismiss)}>Dismiss</button>
      </div>
    </div>
  );
}
