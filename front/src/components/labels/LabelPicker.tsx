"use client";
import { useState, type FormEvent, type KeyboardEvent } from "react";
import { Check, Loader2, Pencil, Plus, Trash2 } from "lucide-react";
import { useIntl } from "react-intl";
import { toast } from "sonner";
import { apiErrorText } from "@/lib/apiErrorText";
import { cn } from "@/lib/utils";
import { LabelDot, labelDotColor } from "./LabelChip";
import { usePostLabels } from "./usePostLabels";
import type { PostLabel } from "@/types/postLabel";

/**
 * Tick the user's labels on or off, or type a new one (made, then ticked on).
 * What a tick does is the caller's: the calendar card attaches it to a saved
 * post at once; a composer may only hold it until save. A name the user already
 * has picks that label instead of making a second one. Each row's pencil opens
 * the label's own edit (name, colour, delete) in place; it never ticks it.
 */
export function LabelPicker({
  selectedIds,
  onToggle,
  blockWrite,
  className,
}: {
  selectedIds: string[];
  /** Turn one label on or off; a rejection is shown as a toast. */
  onToggle: (label: PostLabel, on: boolean) => Promise<void> | void;
  /** The plan gate: true (and the upgrade dialog) when writes are locked. */
  blockWrite?: () => boolean;
  className?: string;
}) {
  const intl = useIntl();
  const { labels, colors, loaded, failed: loadFailed, create, update, remove, refresh } = usePostLabels();
  const [editingId, setEditingId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const selected = new Set(selectedIds);
  const failed = intl.formatMessage({ id: "labels.picker.failed", defaultMessage: "Couldn't update the tags" });

  const toggle = async (label: PostLabel, on: boolean) => {
    if (busyId || blockWrite?.()) return;
    setBusyId(label.id);
    try {
      await onToggle(label, on);
    } catch (e) {
      toast.error(failed, { description: apiErrorText(e, intl) });
    } finally {
      setBusyId(null);
    }
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const clean = name.trim();
    if (!clean || creating || blockWrite?.()) return;
    setCreating(true);
    try {
      const existing = labels.find((l) => l.name.toLowerCase() === clean.toLowerCase());
      const label = existing ?? (await create(clean));
      if (!selected.has(label.id)) await onToggle(label, true);
      setName("");
    } catch (err) {
      toast.error(failed, { description: apiErrorText(err, intl) });
    } finally {
      setCreating(false);
    }
  };

  return (
    <div data-testid="label-picker" className={cn("w-full space-y-2", className)}>
      {loadFailed ? (
        <div className="flex items-center justify-between gap-2 py-1.5 text-sm text-muted-foreground" data-testid="label-picker-error">
          <span>{intl.formatMessage({ id: "labels.picker.load_failed", defaultMessage: "Couldn't load your tags." })}</span>
          <button
            type="button"
            onClick={() => { void refresh(); }}
            className="shrink-0 rounded-xl border border-line2 px-2 py-1 text-xs text-foreground hover:bg-muted"
          >
            {intl.formatMessage({ id: "labels.picker.retry", defaultMessage: "Try again" })}
          </button>
        </div>
      ) : !loaded ? (
        <div className="flex justify-center py-2" role="status">
          <Loader2 className="size-4 animate-spin text-muted-foreground" />
        </div>
      ) : (
        <ul className="max-h-52 space-y-0.5 overflow-y-auto">
          {labels.map((label) => {
            const checked = selected.has(label.id);
            if (editingId === label.id) {
              return (
                <li key={label.id}>
                  <LabelEditor
                    label={label}
                    colors={colors}
                    blockWrite={blockWrite}
                    onSave={(patch) => update(label.id, patch)}
                    onDelete={() => remove(label.id)}
                    onClose={() => setEditingId(null)}
                    failed={failed}
                  />
                </li>
              );
            }
            return (
              <li key={label.id} className="group flex items-center">
                <button
                  type="button"
                  role="checkbox"
                  aria-checked={checked}
                  disabled={busyId === label.id}
                  onClick={() => { void toggle(label, !checked); }}
                  className="flex min-w-0 flex-1 items-center gap-2 px-1.5 py-1.5 pointer-coarse:min-h-11 text-left text-sm hover:bg-muted disabled:opacity-60"
                >
                  <span
                    className={cn(
                      "grid size-4 shrink-0 place-items-center border",
                      checked ? "border-accent bg-accent text-accent-foreground" : "border-input bg-card",
                    )}
                  >
                    {checked && <Check className="size-3" aria-hidden />}
                  </span>
                  <LabelDot label={label} className="size-2" />
                  <span className="min-w-0 truncate">{label.name}</span>
                </button>
                <button
                  type="button"
                  data-testid="label-picker-edit"
                  onClick={() => {
                    if (blockWrite?.()) return;
                    setEditingId(label.id);
                  }}
                  aria-label={intl.formatMessage(
                    { id: "labels.picker.edit", defaultMessage: "Edit {name}" },
                    { name: label.name },
                  )}
                  className="grid size-7 pointer-coarse:size-11 shrink-0 place-items-center rounded-lg text-foreground-tertiary opacity-0 hover:bg-muted hover:text-foreground focus-visible:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100"
                >
                  <Pencil className="size-3" aria-hidden />
                </button>
              </li>
            );
          })}
        </ul>
      )}
      <form onSubmit={(e) => { void submit(e); }} className="flex items-center gap-1.5 border-t border-line2 pt-2">
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={40}
          placeholder={intl.formatMessage({ id: "labels.picker.new_placeholder", defaultMessage: "New tag" })}
          aria-label={intl.formatMessage({ id: "labels.picker.new_label", defaultMessage: "New tag name" })}
          className="min-w-0 flex-1 rounded-xl border border-line2 bg-background px-2 py-1.5 text-sm text-foreground pointer-coarse:h-11"
        />
        <button
          type="submit"
          disabled={!name.trim() || creating}
          aria-label={intl.formatMessage({ id: "labels.picker.add", defaultMessage: "Add tag" })}
          className="grid size-8 pointer-coarse:size-11 shrink-0 place-items-center rounded-lg border border-line2 text-foreground hover:bg-muted disabled:opacity-40"
        >
          {creating ? <Loader2 className="size-3.5 animate-spin" /> : <Plus className="size-3.5" />}
        </button>
      </form>
    </div>
  );
}

/**
 * One label's edit in place of its row: its name (max 40), the palette's
 * colours, Save; Delete asks first, saying the tag leaves every post and the
 * posts stay. Escape closes it without closing the menu around it.
 */
function LabelEditor({
  label,
  colors,
  blockWrite,
  onSave,
  onDelete,
  onClose,
  failed,
}: {
  label: PostLabel;
  colors: string[];
  blockWrite?: () => boolean;
  onSave: (patch: { name?: string; color?: string }) => Promise<unknown>;
  onDelete: () => Promise<void>;
  onClose: () => void;
  failed: string;
}) {
  const intl = useIntl();
  const [name, setName] = useState(label.name);
  const [color, setColor] = useState(label.color);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const clean = name.trim();

  const run = async (act: () => Promise<unknown>) => {
    if (busy || blockWrite?.()) return;
    setBusy(true);
    try {
      await act();
      onClose();
    } catch (e) {
      toast.error(failed, { description: apiErrorText(e, intl) });
      setBusy(false);
    }
  };

  const save = (e: FormEvent) => {
    e.preventDefault();
    if (!clean) return;
    const patch: { name?: string; color?: string } = {};
    if (clean !== label.name) patch.name = clean;
    if (color !== label.color) patch.color = color;
    if (!patch.name && !patch.color) return onClose();
    void run(() => onSave(patch));
  };

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key !== "Escape") return;
    e.preventDefault();
    e.stopPropagation();
    if (confirming) setConfirming(false);
    else onClose();
  };

  const smallButton = "pointer-coarse:min-h-11 pointer-coarse:px-3 rounded-xl border border-line2 px-2 py-1 text-xs text-foreground hover:bg-muted disabled:opacity-40";

  if (confirming) {
    return (
      <div data-testid="label-picker-delete-confirm" onKeyDown={onKeyDown} className="space-y-2 bg-muted/50 p-1.5">
        <p className="text-sm text-foreground">
          {intl.formatMessage(
            {
              id: "labels.picker.delete_confirm",
              defaultMessage: "Delete “{name}”? It comes off every post that has it. The posts stay.",
            },
            { name: label.name },
          )}
        </p>
        <div className="flex justify-end gap-1.5">
          <button type="button" autoFocus disabled={busy} onClick={() => setConfirming(false)} className={smallButton}>
            {intl.formatMessage({ id: "labels.picker.cancel", defaultMessage: "Cancel" })}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => { void run(onDelete); }}
            className="inline-flex items-center gap-1 rounded-xl border border-line2 px-2 py-1 pointer-coarse:min-h-11 pointer-coarse:px-3 text-xs text-block-text hover:bg-muted disabled:opacity-40"
          >
            {busy ? <Loader2 className="size-3 animate-spin" aria-hidden /> : <Trash2 className="size-3" aria-hidden />}
            {intl.formatMessage({ id: "labels.picker.delete_yes", defaultMessage: "Delete tag" })}
          </button>
        </div>
      </div>
    );
  }

  return (
    <form
      data-testid="label-picker-editor"
      onSubmit={save}
      onKeyDown={onKeyDown}
      className="space-y-2 bg-muted/50 p-1.5"
    >
      <input
        value={name}
        onChange={(e) => setName(e.target.value)}
        maxLength={40}
        autoFocus
        aria-label={intl.formatMessage({ id: "labels.picker.name_label", defaultMessage: "Tag name" })}
        className="w-full rounded-xl border border-line2 bg-background px-2 py-1.5 text-sm text-foreground pointer-coarse:h-11"
      />
      {colors.length > 0 && (
        <div
          role="radiogroup"
          aria-label={intl.formatMessage({ id: "labels.picker.color", defaultMessage: "Color" })}
          className="flex flex-wrap gap-1.5 pointer-coarse:gap-2.5"
        >
          {colors.map((token) => (
            <button
              key={token}
              type="button"
              role="radio"
              aria-checked={color === token}
              aria-label={token}
              data-testid="label-picker-swatch"
              onClick={() => setColor(token)}
              className={cn(
                "size-5 pointer-coarse:size-8 rounded-full border border-line2",
                color === token && "ring-2 ring-foreground ring-offset-1 ring-offset-card",
              )}
              style={{ backgroundColor: labelDotColor(token) }}
            />
          ))}
        </div>
      )}
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            if (blockWrite?.()) return;
            setConfirming(true);
          }}
          className="mr-auto inline-flex items-center gap-1 rounded-xl px-1.5 py-1 pointer-coarse:min-h-11 text-xs text-block-text hover:bg-muted disabled:opacity-40"
        >
          <Trash2 className="size-3" aria-hidden />
          {intl.formatMessage({ id: "labels.picker.delete", defaultMessage: "Delete" })}
        </button>
        <button type="button" disabled={busy} onClick={onClose} className={smallButton}>
          {intl.formatMessage({ id: "labels.picker.cancel", defaultMessage: "Cancel" })}
        </button>
        <button type="submit" disabled={busy || !clean} className={cn(smallButton, "inline-flex items-center gap-1")}>
          {busy && <Loader2 className="size-3 animate-spin" aria-hidden />}
          {intl.formatMessage({ id: "labels.picker.save", defaultMessage: "Save" })}
        </button>
      </div>
    </form>
  );
}
