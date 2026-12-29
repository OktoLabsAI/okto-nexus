// Loaded by Nexus into the Pi process of one persistent agent.
import {writeFileSync} from "node:fs";

export default function (pi: any) {
  if (process.env.OKTO_CONSOLE_URL) {
    pi.registerMcpServer("okto-nexus-agent", {
      url: process.env.OKTO_CONSOLE_URL,
      headers: {"x-api-key": "${OKTO_CONSOLE_KEY}"},
    });
  }
  // A person can start or choose another conversation with /new or /resume.
  pi.on("session_start", (_event: any, ctx: any) => {
    const file = process.env.OKTO_CONSOLE_SESSION;
    if (!file) return;
    try {
      writeFileSync(file, JSON.stringify({session_id: ctx.sessionManager.getSessionId(), cwd: ctx.cwd}));
    } catch {
      // Nexus then continues the conversation that it opened.
    }
  });
}
