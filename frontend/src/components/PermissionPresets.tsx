import {useState} from 'react';
import {Copy, Eye, Pencil, Plus, Trash2} from 'lucide-react';
import {api, type PermissionFlags, type PresetRow, type PresetsPayload} from '../api';
import {CatalogExportButton, CatalogImportButton, catalogEntityFilename, uniqueImportedName} from './CatalogTransfer';
import {useConfirm} from './Confirm';
import {countEnabled, mergeFlags} from './PermissionFlagsEditor';
import {PresetEditorModal} from './PresetEditorModal';

const ICON_BTN = "p-1.5 rounded-lg text-surface-400 hover:text-surface-600 dark:hover:text-surface-300 hover:bg-surface-100 dark:hover:bg-white/10 transition-colors";
const ICON_BTN_DANGER = "p-1.5 rounded-lg text-red-400 hover:text-red-500 hover:bg-red-50 dark:hover:bg-red-900/20 transition-colors";

/** Named sets of permissions that a person gives to agents. */
export function PermissionPresets({presets, reload}: {presets: PresetsPayload | null; reload: () => Promise<unknown>}) {
  const {confirm, dialog} = useConfirm({agentModal: true});
  // Editing (null for a new preset), and the flags of the preset that is cloned.
  const [editorOpen, setEditorOpen] = useState<{preset: PresetRow | null; initialFlags?: PermissionFlags} | null>(null);
  return (
    <section>
      {dialog}
      {editorOpen && presets && (
        <PresetEditorModal
          preset={editorOpen.preset}
          registry={presets.registry}
          descriptions={presets.descriptions}
          initialFlags={editorOpen.initialFlags}
          onClose={() => setEditorOpen(null)}
          onSaved={() => {
            void reload();
          }}
        />
      )}
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="mr-auto font-semibold">Permission presets</h2>
        <CatalogImportButton
          catalog="permission-presets"
          onImport={async (value) => {
            if (!presets) {
              throw new Error("Permission presets are still loading.");
            }
            const names = new Set(
              presets.items.map((preset) => preset.name.toLocaleLowerCase()),
            );
            if (!value || typeof value !== "object" || Array.isArray(value)) {
              throw new Error("The permission preset is invalid.");
            }
            const row = value as Record<string, unknown>;
            if (
              typeof row.name !== "string" ||
              !row.flags ||
              typeof row.flags !== "object" ||
              Array.isArray(row.flags)
            ) {
              throw new Error("The permission preset must include a name and flags.");
            }
            const importedFlags = row.flags as Record<string, unknown>;
            const validFlags = Object.values(importedFlags).every(
              (group) =>
                !!group &&
                typeof group === "object" &&
                !Array.isArray(group) &&
                Object.values(group as Record<string, unknown>).every(
                  (flag) => typeof flag === "boolean" || typeof flag === "number",
                ),
            );
            if (!validFlags) {
              throw new Error("The permission preset contains invalid flags.");
            }
            // Imports always CREATE a custom copy. A colliding default or
            // custom name is renamed; built-ins are never updated.
            await api.createPreset({
              name: uniqueImportedName(row.name, names),
              description:
                typeof row.description === "string" ? row.description : undefined,
              flags: mergeFlags(presets.registry, row.flags as PermissionFlags),
            });
            await reload();
          }}
        />
        <button
          className="btn btn-primary"
          onClick={() => setEditorOpen({ preset: null })}
          data-testid="new-preset"
        >
          <Plus size={14} /> New preset
        </button>
      </div>
      <div className="mt-3 space-y-4" data-testid="presets-panel">
        {(["builtin", "custom"] as const).map((section) => {
          const items = (presets?.items ?? []).filter((p) =>
            section === "builtin" ? p.is_builtin : !p.is_builtin,
          );
          return (
            <div key={section}>
              <h3 className="text-xs font-medium uppercase tracking-wider text-surface-400 dark:text-surface-500 mb-2">
                {section === "builtin" ? "Built-in" : "Custom"}
              </h3>
              {items.length === 0 && section === "custom" && (
                <p className="text-xs text-surface-400 dark:text-surface-500">
                  No custom presets yet — create one or clone a built-in.
                </p>
              )}
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4 gap-2">
                {items.map((p) => {
                  const counts = countEnabled(
                    mergeFlags(presets?.registry ?? {}, p.flags),
                  );
                  return (
                    <div
                      key={p.preset_id}
                      className={`rounded-xl border p-3 transition-colors hover:border-accent-300 dark:hover:border-accent-700 ${
                        p.is_builtin
                          ? "border-surface-200 dark:border-surface-700"
                          : "border-accent-200 dark:border-accent-800/50 bg-accent-50/30 dark:bg-accent-900/10"
                      }`}
                      data-testid={`preset-${p.preset_id}`}
                    >
                      <div className="flex items-center gap-2">
                        <span className="font-medium text-sm text-surface-900 dark:text-surface-100">
                          {p.name}
                        </span>
                        <span
                          className={`chip text-[10px] ${
                            counts.enabled === counts.total
                              ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300"
                              : "bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300"
                          }`}
                        >
                          {counts.enabled}/{counts.total}
                        </span>
                        <div className="ml-auto flex gap-1">
                          <button
                            className={ICON_BTN}
                            title={p.is_builtin ? "View" : "Edit"}
                            onClick={() => setEditorOpen({ preset: p })}
                          >
                            {p.is_builtin ? <Eye size={14} /> : <Pencil size={14} />}
                          </button>
                          <button
                            className={ICON_BTN}
                            title="Clone"
                            onClick={() =>
                              setEditorOpen({
                                preset: null,
                                initialFlags: mergeFlags(
                                  presets?.registry ?? {},
                                  p.flags,
                                ),
                              })
                            }
                          >
                            <Copy size={14} />
                          </button>
                          {!p.is_builtin && (
                            <button
                              className={ICON_BTN_DANGER}
                              title="Delete"
                              onClick={() =>
                                confirm({
                                  title: "Delete preset?",
                                  body: (
                                    <span>
                                      <b>{p.name}</b> will be removed. Agents using
                                      it keep their current flags; only the preset
                                      reference is cleared.
                                    </span>
                                  ),
                                  onConfirm: async () => {
                                    await api.deletePreset(p.preset_id);
                                    await reload();
                                  },
                                })
                              }
                            >
                              <Trash2 size={14} />
                            </button>
                          )}
                        </div>
                      </div>
                      {p.description && (
                        <p className="text-xs text-surface-500 dark:text-surface-400 mt-1">
                          {p.description}
                        </p>
                      )}
                      <div className="mt-2 flex items-center justify-between gap-2">
                        <button
                          className="text-[10px] font-medium text-accent-600 hover:text-accent-700 dark:text-accent-400 dark:hover:text-accent-300"
                          onClick={() => setEditorOpen({ preset: p })}
                        >
                          {p.is_builtin ? "View permissions · read-only" : "View or edit permissions"} →
                        </button>
                        <CatalogExportButton
                          catalog="permission-presets"
                          filename={catalogEntityFilename(
                            "okto-nexus-permission-preset",
                            p.name,
                          )}
                          className="btn btn-secondary !px-2 !py-1 !text-[10px] shrink-0"
                          label="Export JSON"
                          title={`Export ${p.name} as JSON`}
                          testId={`export-permission-preset-${p.preset_id}`}
                          onExport={() => ({
                            name: p.name,
                            description: p.description,
                            flags: mergeFlags(presets?.registry ?? {}, p.flags),
                          })}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
