// Operator notifications (issue #78). "Unread" is the server-side delivery
// state of a message: a delivery to the operator that is
// still in the unread state. The browser keeps one marker, the created_at of
// the newest unread delivery that the operator has already seen. Messages at
// or before the marker do not count for the badge or the toast.

export const OPERATOR = "operator";
export const OPERATOR_SEEN_KEY = "okto-nexus-operator-seen";
export const BROWSER_NOTIFY_KEY = "okto-nexus-operator-notify";

// The page that shows the messages for the operator. Opening it marks them as seen.
export const OPERATOR_VIEWS: readonly string[] = ["Chat"];

export interface OperatorUnreadItem {
  message_id: string;
  workspace_id: string;
  from_agent_id: string;
  subject: string | null;
  preview: string;
  created_at: string;
  // Present when the message is about work that was handed over.
  handoff?: { kind: string; text: string };
}

export interface OperatorUnread {
  count: number;
  latest_created_at: string | null;
  items: OperatorUnreadItem[];
}

// Items that the toast logic has not reported yet.
export function newItems(
  items: OperatorUnreadItem[],
  reported: ReadonlySet<string>,
): OperatorUnreadItem[] {
  return items.filter((item) => !reported.has(item.message_id));
}

export function readSeenMarker(): string | null {
  try {
    return localStorage.getItem(OPERATOR_SEEN_KEY);
  } catch {
    return null;
  }
}

export function writeSeenMarker(value: string): void {
  try {
    localStorage.setItem(OPERATOR_SEEN_KEY, value);
  } catch {
    /* storage is optional */
  }
}

export function browserNotifyEnabled(): boolean {
  try {
    return (
      localStorage.getItem(BROWSER_NOTIFY_KEY) === "on" &&
      typeof Notification !== "undefined" &&
      Notification.permission === "granted"
    );
  } catch {
    return false;
  }
}

// Turn the browser notification on or off. Turning it on asks for the
// permission. Returns the state that applies after the call.
export async function setBrowserNotify(on: boolean): Promise<boolean> {
  if (!on) {
    localStorage.setItem(BROWSER_NOTIFY_KEY, "off");
    return false;
  }
  if (typeof Notification === "undefined") return false;
  const permission =
    Notification.permission === "default"
      ? await Notification.requestPermission()
      : Notification.permission;
  const granted = permission === "granted";
  localStorage.setItem(BROWSER_NOTIFY_KEY, granted ? "on" : "off");
  return granted;
}

const TITLES: Record<string, string> = {
  "handoff.directed": "gave you work",
  "handoff.completed": "finished the work",
  "handoff.rejected": "did not accept the work",
  "handoff.verification_requested": "asks you to check the work",
};
/** ``name`` is what the person calls the agent. Without it, its id. */
export function toastTitle(item: OperatorUnreadItem, name = item.from_agent_id): string {
  const about = item.handoff && TITLES[item.handoff.kind];
  return about ? `${name} ${about}` : `New message from ${name}`;
}

/** The words of the message. The subject of an answer can have only an id. */
export function toastText(item: OperatorUnreadItem): string {
  const words = item.handoff?.text || (/\b(hof|msg)_[0-9a-f]/.test(item.subject ?? "") ? "" : item.subject) || item.preview;
  return words.split("\n").find((line) => line.trim())?.trim() || "(no text)";
}

// Show a browser notification for an item while the tab is in the background.
export function notifyInBackground(
  item: OperatorUnreadItem,
  onClick: () => void,
  name?: string,
): void {
  if (!document.hidden || !browserNotifyEnabled()) return;
  const note = new Notification(toastTitle(item, name), {
    body: toastText(item),
    tag: item.message_id,
  });
  note.onclick = () => {
    window.focus();
    onClick();
    note.close();
  };
}
