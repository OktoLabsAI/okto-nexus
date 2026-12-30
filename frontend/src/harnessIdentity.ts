// Which harness an agent uses, and its mark. The marks belong to their owners
// and only say which program runs the agent.
export type HarnessId = 'claude_code' | 'codex' | 'antigravity' | 'pi';
export interface HarnessMark {label: string; color: string | null; viewBox: string; path: string}

export const HARNESSES: Record<HarnessId, HarnessMark> = {
  // Sources and licenses: public/logos/THIRD_PARTY.txt.
  claude_code: {label: 'Claude Code', color: '#d97757', viewBox: '0 0 24 24',
    path: 'M20.998 10.949H24v3.102h-3v3.028h-1.487V20H18v-2.921h-1.487V20H15v-2.921H9V20H7.488v-2.921H6V20H4.487v-2.921H3V14.05H0V10.95h3V5h17.998v5.949zM6 10.949h1.488V8.102H6v2.847zm10.51 0H18V8.102h-1.49v2.847z'},
  codex: {label: 'Codex', color: null, viewBox: '0 0 24 24',
    path: 'M8.086.457a6.105 6.105 0 013.046-.415c1.333.153 2.521.72 3.564 1.7a.117.117 0 00.107.029c1.408-.346 2.762-.224 4.061.366l.063.03.154.076c1.357.703 2.33 1.77 2.918 3.198.278.679.418 1.388.421 2.126a5.655 5.655 0 01-.18 1.631.167.167 0 00.04.155 5.982 5.982 0 011.578 2.891c.385 1.901-.01 3.615-1.183 5.14l-.182.22a6.063 6.063 0 01-2.934 1.851.162.162 0 00-.108.102c-.255.736-.511 1.364-.987 1.992-1.199 1.582-2.962 2.462-4.948 2.451-1.583-.008-2.986-.587-4.21-1.736a.145.145 0 00-.14-.032c-.518.167-1.04.191-1.604.185a5.924 5.924 0 01-2.595-.622 6.058 6.058 0 01-2.146-1.781c-.203-.269-.404-.522-.551-.821a7.74 7.74 0 01-.495-1.283 6.11 6.11 0 01-.017-3.064.166.166 0 00.008-.074.115.115 0 00-.037-.064 5.958 5.958 0 01-1.38-2.202 5.196 5.196 0 01-.333-1.589 6.915 6.915 0 01.188-2.132c.45-1.484 1.309-2.648 2.577-3.493.282-.188.55-.334.802-.438.286-.12.573-.22.861-.304a.129.129 0 00.087-.087A6.016 6.016 0 015.635 2.31C6.315 1.464 7.132.846 8.086.457zm-.804 7.85a.848.848 0 00-1.473.842l1.694 2.965-1.688 2.848a.849.849 0 001.46.864l1.94-3.272a.849.849 0 00.007-.854l-1.94-3.393zm5.446 6.24a.849.849 0 000 1.695h4.848a.849.849 0 000-1.696h-4.848z'},
  antigravity: {label: 'Antigravity', color: '#4285f4', viewBox: '0 0 24 24',
    path: 'M21.751 22.607c1.34 1.005 3.35.335 1.508-1.508C17.73 15.74 18.904 1 12.037 1 5.17 1 6.342 15.74.815 21.1c-2.01 2.009.167 2.511 1.507 1.506 5.192-3.517 4.857-9.714 9.715-9.714 4.857 0 4.522 6.197 9.714 9.715z'},
  pi: {label: 'Pi', color: null, viewBox: '-40 -40 640 640',
    path: 'M420 280H280V140H0V0H420V280ZM560 560H420V280H560V560ZM140 560H0V140H140V280H280V420H140V560Z'},
};

/** Reads the names that Nexus, its adapters and the MCP clients use. */
export function harnessId(name: unknown): HarnessId | null {
  const words = typeof name === 'string' ? name.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean) : [];
  if (words.includes('claude') && (words.includes('code') || words.includes('stream'))) return 'claude_code';
  if (words.includes('codex')) return 'codex';
  if (words.includes('antigravity')) return 'antigravity';
  return words.includes('pi') ? 'pi' : null;
}

/** A persistent agent has one harness. For the others, what the client says about itself is more exact than what the person chose. */
export function agentHarness(agent: {harness?: string | null; metadata?: Record<string, unknown> | null; mcp?: {client: string | null} | null}): {id: HarnessId | null; label: string | null} {
  const own = harnessId(agent.harness);
  if (own) return {id: own, label: HARNESSES[own].label};
  const said = agent.mcp?.client ?? null, id = harnessId(said) ?? (said ? null : harnessId(agent.metadata?.harness));
  return {id, label: id ? HARNESSES[id].label : said};
}
