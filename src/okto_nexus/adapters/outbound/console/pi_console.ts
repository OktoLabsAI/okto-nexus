// Loaded by Nexus into the Pi process of one persistent agent.
import {spawn} from "node:child_process";
import {writeFileSync} from "node:fs";

export default function (pi: any) {
  const {OKTO_CONSOLE_URL: url, OKTO_CONSOLE_SESSION: report, OKTO_CONSOLE_INBOX: inbox,
    OKTO_CONSOLE_PYTHON: python, OKTO_CONSOLE_RECEIVER: receiver} = process.env;
  if (url) {
    pi.registerMcpServer("okto-nexus-agent", {url, headers: {"x-api-key": "${OKTO_CONSOLE_KEY}"}});
  }

  // One process waits for the next message. Its text enters the conversation:
  // now when Pi is idle, or after the tools that Pi runs at this moment.
  let waiting: any = null;
  const receive = () => {
    const child = spawn(python!, ["-I", "-S", receiver!], {stdio: ["ignore", "ignore", "pipe"]});
    const parts: any[] = [];
    waiting = child;
    child.stderr.on("data", (part: any) => parts.push(part));
    child.on("error", () => {});
    child.on("close", (code: number | null) => {
      if (waiting !== child) return;
      if (code === 2) pi.sendUserMessage(Buffer.concat(parts).toString("utf8"), {deliverAs: "steer"});
      const next = setTimeout(() => {if (waiting === child) receive();}, code === 2 ? 0 : 1000);
      next.unref();
    });
  };

  // A person can start or choose another conversation with /new or /resume.
  pi.on("session_start", (_event: any, ctx: any) => {
    if (report) {
      try {
        writeFileSync(report, JSON.stringify({session_id: ctx.sessionManager.getSessionId(), cwd: ctx.cwd}));
      } catch {
        // Nexus then continues the conversation that it opened.
      }
    }
    if (inbox && python && receiver) receive();
  });
  pi.on("session_shutdown", () => {
    const child = waiting;
    waiting = null;
    child?.kill();
  });
}
