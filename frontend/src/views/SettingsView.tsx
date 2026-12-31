import { SettingsDrafts, type SettingsDraft } from "../components/SettingsDrafts";
// The settings that a person changes are on one page. The parameters of the
// Server are in the expert view. Precedence: CLI > environment > saved > default.

import { useCallback, useEffect, useMemo, useState } from "react";
import { Moon, RotateCcw, Save, Smartphone, Sun, Trash2 } from "lucide-react";
import { api, ApiError, type NexusInfo, type SettingItem } from "../api";
import { phonesApi } from "../phonesApi";
import { browserNotifyEnabled, setBrowserNotify } from "../operatorUnread";
import { useConfirm } from "../components/Confirm";
import { useTheme } from "../hooks/useTheme";
import { OperatorAccess } from "../components/OperatorAccess";
import { RuntimePolicy } from "../components/RuntimePolicy";
import { TabbedPage } from "../components/TabbedPage";
import { ACCESS, cleanupSummary, ESSENTIAL, EXPERT_TABS, expertItems, MOBILE, mobileItems, NAMED, serverAddressHelp, type ExpertTab } from "../settingsLayout";

function labelOf(key: string): string {
  return key
    .replace(/_/g, " ")
    .replace(/\b(ttl|ms|md)\b/g, (m) => m.toUpperCase())
    .replace(/^./, (c) => c.toUpperCase());
}

function choiceLabel(item: SettingItem, choice: string): string {
  if (item.key === "remote_machine_policy") {
    return ({ manual: "Require approval (default)", deny: "Deny another machine", auto_replace: "Accept and revoke previous machine" } as Record<string, string>)[choice] ?? choice;
  }
  if (item.key === "transport_security") {
    return choice === "http_https"
      ? "HTTP + HTTPS / WS + WSS (default)"
      : "HTTPS / WSS only";
  }
  const named = NAMED[item.key]?.choices?.[choice];
  if (named) return named;
  return choice;
}

export function SettingField({
  item,
  draft,
  onChange,
  problem,
}: {
  item: SettingItem;
  draft: unknown;
  onChange: (value: unknown) => void;
  /** Why Nexus did not save this value. */
  problem?: string;
}) {
  const value = draft ?? item.value;
  const outOfRange =
    item.type === "int" &&
    (!Number.isFinite(Number(value)) ||
      (item.min !== null && Number(value) < item.min) ||
      (item.max !== null && Number(value) > item.max));
  const dirty = draft !== undefined && draft !== item.value;
  const named = NAMED[item.key];
  const id = `setting-input-${item.key}`;

  return (
    <div data-testid={`setting-${item.key}`}>
      <label htmlFor={`setting-input-${item.key}`} className="text-xs font-medium text-surface-700 dark:text-surface-200 mb-0.5 flex items-center gap-2">
        {named?.label ?? labelOf(item.key)}
        {!item.editable && (
          <span className="chip bg-surface-200 text-surface-600 dark:bg-surface-700 dark:text-surface-300">
            cli/env
          </span>
        )}
        {item.requires_restart && (
          <span className="chip bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300">
            restart
          </span>
        )}
        {dirty && (
          <span className="w-1.5 h-1.5 rounded-full bg-accent-500" title="modified" />
        )}
      </label>
      {!problem && <p id={`${id}-help`} className="mb-1.5 text-xs text-surface-500 dark:text-surface-400">{item.key === "mobile_server_address" ? serverAddressHelp(value) : named?.help ?? item.description}</p>}
      <div className="flex items-center gap-2">
        {item.type === "bool" ? (
          <input
            id={`setting-input-${item.key}`}
            type="checkbox"
            checked={Boolean(value)}
            disabled={!item.editable}
            onChange={(e) => onChange(e.target.checked)}
            className="accent-accent-500"
          />
        ) : item.type === "enum" ? (
          <select
            id={`setting-input-${item.key}`}
            value={String(value)}
            disabled={!item.editable}
            onChange={(e) => onChange(e.target.value)}
            className="text-xs px-2 py-1 rounded-lg border border-surface-300 dark:border-surface-600 bg-white dark:bg-surface-800 disabled:opacity-50"
          >
            {(item.choices ?? []).map((c) => (
              <option key={c} value={c}>
                {choiceLabel(item, c)}
              </option>
            ))}
          </select>
        ) : item.type === "text" ? (
          <input
            id={id}
            type="text"
            value={String(value)}
            disabled={!item.editable}
            onChange={(e) => onChange(e.target.value)}
            placeholder="relay1.example.com"
            inputMode="url"
            autoCapitalize="none"
            autoComplete="off"
            spellCheck={false}
            aria-invalid={!!problem}
            aria-describedby={`${id}-${problem ? "problem" : "help"}`}
            className={`w-full max-w-sm text-sm px-2 py-1.5 rounded-lg border bg-white dark:bg-surface-800 disabled:opacity-50 ${
              problem ? "border-red-400" : "border-surface-300 dark:border-surface-600"
            }`}
          />
        ) : (
          <>
            <input
              id={`setting-input-${item.key}`}
              type="number"
              min={item.min ?? undefined}
              max={item.max ?? undefined}
              value={Number(value)}
              disabled={!item.editable}
              onChange={(e) => onChange(e.target.value)}
              className={`w-28 text-xs px-2 py-1 rounded-lg border bg-white dark:bg-surface-800 disabled:opacity-50 ${
                outOfRange
                  ? "border-red-400"
                  : "border-surface-300 dark:border-surface-600"
              }`}
            />
            <span className="text-[10px] text-surface-400">
              {item.min}–{item.max}
            </span>
          </>
        )}
      </div>
      {problem && <p id={`${id}-problem`} className="mt-1.5 text-xs text-red-600 dark:text-red-400">{problem}</p>}
    </div>
  );
}

export function SettingsView({
  onSettingsApplied, onPendingChange, onPhones,
}: {
  onSettingsApplied?: () => void | Promise<unknown>;
  onPendingChange?: (pending: boolean) => void;
  onPhones?: () => void;
}) {
  const { theme, toggle } = useTheme();
  const [themeDraft, setThemeDraft] = useState(theme);
  const [expert, setExpert] = useState(false);
  const [tab, setTab] = useState<ExpertTab>(EXPERT_TABS[0]);
  const [sections, setSections] = useState<Record<string, SettingsDraft>>({});
  const register = useCallback((id: string, draft: SettingsDraft | null) => {
    setSections(current => {const next = {...current}; if (draft) next[id] = draft; else delete next[id]; return next;});
  }, []);
  const { confirm, dialog } = useConfirm();
  const [info, setInfo] = useState<NexusInfo | null>(null);
  const [items, setItems] = useState<SettingItem[]>([]);
  const [drafts, setDrafts] = useState<Record<string, unknown>>({});
  const [saving, setSaving] = useState(false);
  const [keepAgents, setKeepAgents] = useState(true);
  const [report, setReport] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refused, setRefused] = useState<{ key: string; message: string } | null>(null);
  const [elsewhere, setElsewhere] = useState(false);

  const loadSettings = () =>
    api
      .settings()
      .then(({ items }) => {
        setItems(items);
        setDrafts({});
      })
      .catch((exc) => setError((exc as Error).message));

  useEffect(() => {
    api
      .info()
      .then(setInfo)
      .catch(() => undefined);
    phonesApi
      .list()
      .catch((exc) => setElsewhere(exc instanceof ApiError && exc.status === 403));
    loadSettings();
  }, []);

  const dirtyKeys = useMemo(
    () =>
      Object.keys(drafts).filter((key) => {
        const item = items.find((i) => i.key === key);
        return item && (item.type === "int" ? Number(drafts[key]) !== Number(item.value) : drafts[key] !== item.value);
      }),
    [drafts, items],
  );
  const dirty = dirtyKeys.length > 0 || themeDraft !== theme || Object.values(sections).some(s => s.dirty);
  const invalid = items.some(item => dirtyKeys.includes(item.key) && item.type === 'int' &&
    (drafts[item.key] === '' || !Number.isInteger(Number(drafts[item.key])) || (item.min !== null && Number(drafts[item.key]) < item.min) || (item.max !== null && Number(drafts[item.key]) > item.max)));
  const blocked = invalid || Object.values(sections).some(s => s.dirty && !s.valid);
  useEffect(() => {onPendingChange?.(dirty || saving); return () => onPendingChange?.(false);}, [dirty, saving, onPendingChange]);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {if (dirty || saving) {event.preventDefault(); event.returnValue = '';}};
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty, saving]);
  const restartTouched = dirtyKeys.some(
    (key) => items.find((i) => i.key === key)?.requires_restart,
  );

  const save = async () => {
    if (blocked || saving) return;
    setSaving(true);
    setReport(null);
    setRefused(null);
    let note = "";
    try {
      const changes: Record<string, unknown> = {};
      for (const key of dirtyKeys) changes[key] = items.find(i => i.key === key)?.type === 'int' ? Number(drafts[key]) : drafts[key];
      // Each endpoint commits independently. Clear only successful sections so retry is safe.
      if (dirtyKeys.length) {
        const { applied } = await api.updateSettings(changes);
        // Nexus can clean a value: "https://name/" becomes "name".
        setItems(current => current.map(item => Object.hasOwn(applied, item.key) ? {...item, value: applied[item.key] as SettingItem['value']} : item));
        setDrafts({});
        if (applied.mobile_server_address && (await phonesApi.list().catch(() => null))?.phones.length)
          note = " Your phones learn the new address the next time they connect at home.";
      }
      for (const [id, section] of Object.entries(sections).sort(([a], [b]) => Number(a === 'operator') - Number(b === 'operator'))) {
        if (section.dirty && !await section.save()) throw new Error(`Could not save ${id}. The other changes were saved.`);
      }
      if (themeDraft !== theme) toggle();
      await onSettingsApplied?.();
      setReport(`Settings saved and applied.${note}`);
      setError(null);
    } catch (exc) {
      const key = exc instanceof ApiError ? (exc.details as { key?: string } | undefined)?.key : undefined;
      if (key && Object.hasOwn(MOBILE, key)) {
        setRefused({ key, message: (exc as Error).message });
        setError(`Nothing was saved. Correct “${MOBILE[key].label}” first.`);
      } else setError((exc as Error).message);
    } finally {
      setSaving(false);
    }
  };
  // After the fields are enabled again.
  useEffect(() => {if (refused && !saving) document.getElementById(`setting-input-${refused.key}`)?.focus();}, [refused, saving]);

  const runPrune = async (trial: boolean) => {
    try {
      const result = await api.prune(trial);
      setReport(cleanupSummary(result, trial));
      setError(null);
    } catch (exc) {
      setError((exc as Error).message);
    }
  };
  const change = (item: SettingItem) => (value: unknown) => {
    setDrafts((current) => {
      const next = { ...current, [item.key]: value };
      // Nobody sees the address now, so nobody could correct it.
      if (item.key === "mobile_app_enabled" && !value) delete next.mobile_server_address;
      return next;
    });
    if (refused) { setRefused(null); setError(null); }
  };
  const field = (item: SettingItem) => <SettingField key={item.key} item={item} draft={drafts[item.key]} onChange={change(item)}
    problem={refused?.key === item.key ? refused.message : undefined} />;
  const listed = (group: typeof ESSENTIAL) => Object.keys(group).flatMap(key => items.filter(item => item.key === key));
  const localOnly = items.find(item => item.key === 'dashboard_local_only');
  const mobile = mobileItems(items, drafts);
  const shown = expertItems(items, tab, drafts);

  return (
    <SettingsDrafts.Provider value={register}><div className="h-full min-h-0 flex flex-col">
      {dialog}
      <header className="shrink-0 px-6 pt-5 pb-4 flex flex-wrap items-center gap-3">
        <div className="mr-auto"><h1 className="text-lg font-semibold">{expert ? 'Expert settings' : 'Settings'}</h1>
          <p className="mt-1 text-sm text-surface-500">{expert ? 'The parameters of the Server. The defaults are right for almost everyone.' : 'Changes on this page are saved together.'}</p></div>
        <button className="btn btn-secondary" data-testid="settings-expert" onClick={() => setExpert(value => !value)}>{expert ? 'Back to settings' : 'Expert settings'}</button>
      </header>
      {/* Both views stay mounted, so a draft of one view is not lost in the other. */}
      <fieldset disabled={saving} hidden={expert} className="min-h-0 min-w-0 flex-1 overflow-y-auto px-6 pb-6"><div className="max-w-3xl space-y-5">
        <section className="panel p-5 flex items-center justify-between gap-3 text-sm">
          <div><h2 className="font-semibold">Appearance</h2><p className="text-xs text-surface-500">This browser remembers it.</p></div>
          <button className="btn btn-secondary" onClick={() => setThemeDraft(value => value === "dark" ? "light" : "dark")}>
            {themeDraft === "dark" ? <Sun size={14} /> : <Moon size={14} />}
            {themeDraft === "dark" ? "Switch to light" : "Switch to dark"}
          </button>
        </section>
        <OperatorNotifications />
        <section className="panel p-5 space-y-5" data-testid="mobile-settings"><h2 className="text-sm font-semibold">Mobile app</h2>
          {elsewhere && <p className="text-xs text-surface-500">Change this on the computer that runs Nexus.</p>}
          <fieldset disabled={elsewhere} className="space-y-5">{mobile.map(field)}</fieldset>
          {mobile[0]?.value === true && !elsewhere && <button className="btn btn-secondary" onClick={onPhones}><Smartphone size={14}/>Open Phones</button>}
        </section>
        <section className="panel p-5 space-y-5" data-testid="essential-settings"><h2 className="text-sm font-semibold">Agents and data</h2>
          {listed(ESSENTIAL).map(field)}
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-surface-200 pt-4 text-sm dark:border-surface-700">
            <div><p className="font-medium">Clean up now</p><p className="text-xs text-surface-500">Deletes old messages, events and ended sessions.</p></div>
            <div className="flex gap-2"><button className="btn btn-secondary" onClick={() => runPrune(true)}>Check</button>
              <button className="btn btn-secondary" onClick={() => confirm({title: 'Delete the old data?', body: 'Everything older than the days that you chose is deleted for good.',
                onConfirm: () => runPrune(false)})}>Clean up</button></div>
          </div>
        </section>
        <section className="panel p-5 space-y-5" data-testid="access-settings"><h2 className="text-sm font-semibold">Security</h2>
          {listed(ACCESS).map(field)}
        </section>
        <OperatorAccess localOnly={localOnly?.value === true} fixed={localOnly?.editable === false} />
        <section className="panel p-5 flex flex-wrap items-start justify-between gap-4 text-sm">
          <div className="min-w-0"><h2 className="font-semibold text-red-700 dark:text-red-400">Reset the database</h2>
            <p className="mt-1 text-xs text-surface-500">Deletes all messages, handoffs, sessions and events, and stops the work that runs. You cannot undo it.</p>
            <label className="mt-2 flex items-center gap-2 text-xs"><input type="checkbox" checked={keepAgents} onChange={(e) => setKeepAgents(e.target.checked)} className="accent-accent-500"/>
              Keep the agents, their keys and their connections</label></div>
          <button className="btn btn-danger shrink-0" data-testid="reset-db" onClick={() =>
              confirm({
                title: "Reset the database?",
                body: (
                  <span>
                    The entire operational history will be permanently
                    erased.{" "}
                    {keepAgents ? (
                      <b>Agents, keys, workspaces and connection settings will be preserved. Running executions will stop and agents will reconnect automatically.</b>
                    ) : (
                      <b className="text-red-500">
                        Agents and keys will ALSO be erased — every MCP
                        client loses access.
                      </b>
                    )}
                  </span>
                ),
                onConfirm: async () => {
                  try {
                    let result = await api.reset(keepAgents);
                    while (result.pending) {
                      const phases: Record<string, string> = {
                        stopping_executions: "Stopping running executions…",
                        clearing_history: "Clearing history…",
                        reconnecting: "Reconnecting agents…",
                      };
                      setReport(phases[String(result.phase)] ?? "Reset in progress…");
                      await new Promise((resolve) => setTimeout(resolve, 1000));
                      result = await api.resetStatus();
                    }
                    setReport("The database was reset.");
                    setError(null);
                  } catch (exc) {
                    setError((exc as Error).message);
                  }
                },
              })
            }>
            <Trash2 size={14} /> Reset…
          </button>
        </section>
        {info && <p className="text-xs text-surface-500">Okto Nexus {String(info.package_version ?? '')}</p>}
      </div></fieldset>
      <fieldset disabled={saving} hidden={!expert} className="min-h-0 min-w-0 flex-1">
        <TabbedPage label="Expert settings" tabs={EXPERT_TABS} tab={tab} onTab={name => setTab(name as ExpertTab)}><div className="h-full overflow-y-auto p-6"><div className="max-w-5xl space-y-5">
          <div className="panel p-5 text-sm" hidden={tab !== 'Connections'}><RuntimePolicy /></div>
          <section className="panel p-5 space-y-4" data-testid={`expert-${tab.toLowerCase()}`}>
            <div className="flex items-start justify-between gap-3">
              <p className="text-xs text-surface-500">A value that the command line or the environment sets shows{" "}
                <span className="chip bg-surface-200 text-surface-600 dark:bg-surface-700 dark:text-surface-300">cli/env</span> and does not change here.</p>
              <button className="btn btn-secondary shrink-0 !text-xs" onClick={() => setDrafts(current => ({...current, ...Object.fromEntries(shown.filter(i => i.editable).map(i => [i.key, i.default]))}))}><RotateCcw size={12}/> Use the defaults</button>
            </div>
            <div className="grid grid-cols-1 gap-x-6 gap-y-4 sm:grid-cols-2">{shown.map(field)}</div>
          </section></div></div></TabbedPage>
      </fieldset>
      <footer className="shrink-0 border-t border-surface-200 dark:border-surface-800 bg-white dark:bg-surface-950 px-6 py-4 flex items-center justify-between gap-4">
        <div className="min-w-0 text-xs" aria-live="polite">{error ? <p role="alert" className="text-red-500">{error}</p> : report && !dirty ? <p className="break-words">{report}</p>
          : restartTouched ? <p className="text-amber-700 dark:text-amber-300">Some of these changes start after you restart Nexus.</p>
          : <p className="text-surface-500">{dirty ? 'You have changes that are not saved.' : 'Everything is saved.'}</p>}</div>
        <button className="btn btn-primary shrink-0" disabled={!dirty || blocked || saving} onClick={() => void save()} data-testid="save-settings"><Save size={14}/>{saving ? 'Saving…' : 'Save changes'}</button>
      </footer>
    </div></SettingsDrafts.Provider>
  );
}

// Browser notification for new operator messages (issue #78). The switch is a
// preference of this browser: it is stored in localStorage and takes effect at
// once, so it does not join the unsaved-settings drafts.
function OperatorNotifications() {
  const supported = typeof Notification !== "undefined";
  const [enabled, setEnabled] = useState(browserNotifyEnabled);
  const [note, setNote] = useState<string | null>(null);
  const toggle = async () => {
    const next = await setBrowserNotify(!enabled);
    setEnabled(next);
    setNote(
      !enabled && !next
        ? "The browser did not grant the notification permission."
        : null,
    );
  };
  return (
    <section className="panel p-5 space-y-3" data-testid="operator-notifications">
      <h2 className="font-display font-semibold text-sm">Operator notifications</h2>
      <div className="flex items-center justify-between gap-3 text-sm">
        <span
          className="text-surface-600 dark:text-surface-400"
          title="Shows a browser notification when a message for the operator arrives and this tab is in the background. The preference is saved in this browser."
        >
          Browser notification for new operator messages
        </span>
        <button
          className="btn btn-secondary"
          onClick={() => void toggle()}
          disabled={!supported}
          aria-pressed={enabled}
          data-testid="operator-notify-toggle"
        >
          {enabled ? "On" : "Off"}
        </button>
      </div>
      {!supported && (
        <p className="text-[11px] text-surface-400">This browser has no Notification support.</p>
      )}
      {note && <p role="status" className="text-[11px] text-amber-600">{note}</p>}
    </section>
  );
}
