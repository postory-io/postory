"use client";

import { useEffect, useRef, useState, type RefObject } from "react";
import { Ban, Check, Loader2, Trash2 } from "lucide-react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { ElementMenu } from "@/components/elements/ElementMenu";
import { useComposerElements } from "@/components/elements/useComposerElements";
import { SegmentGroup } from "@/components/chat/composer/settings";
import { useLibraryUploads } from "@/components/media/useLibraryUploads";
import { Button } from "@/components/ui/button";
import { useDiscardGuard } from "@/components/ui/discard-guard";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { Hint } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { ApiError, isLimitError } from "@/services/api";
import {
  SKILL_DESCRIPTION_MAX,
  SKILL_INSTRUCTIONS_MAX,
  SKILL_NAME_MAX,
  SKILL_SLUG_MAX,
  type CreateSkillRequest,
  type Skill,
  type SkillKind,
} from "@/types/skill";

import { SkillTextarea } from "./InlineSkillText";
import { AutoApplyHelp } from "./AutoApplyHelp";
import { SkillCoverField } from "./SkillCoverField";
import { cleanSlug, slugifySkillName } from "./skillText";

interface SkillFormProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The skill being edited; null creates one. */
  skill: Skill | null;
  /** Saves the draft; a refusal (a taken command, the limit) is thrown and said in the form. */
  onSubmit: (draft: CreateSkillRequest) => Promise<void>;
  /** Asks to delete the skill being edited (the caller confirms); a default's Delete is disabled. */
  onDelete?: () => void;
  /** Disables or enables the skill being edited, at once and apart from Save. */
  onSetEnabled?: (enabled: boolean) => Promise<void>;
}

/** Create or edit a skill — one form for both. */
export function SkillForm({ open, onOpenChange, skill, onSubmit, onDelete, onSetEnabled }: SkillFormProps) {
  const intl = useIntl();
  // What Disable / Enable made of it while open: the header says so.
  const [toggled, setToggled] = useState<boolean | null>(null);
  if (!open && toggled !== null) setToggled(null);
  const enabled = toggled ?? skill?.enabled ?? true;
  const guard = useDiscardGuard(onOpenChange);
  const savingRef = useRef(false);
  return (
    <>
    {/* While it saves it stays open: a refusal is said in the form, over what was typed. */}
    <ResponsiveModal open={open} onOpenChange={(next) => { if (!savingRef.current) guard.onOpenChange(next); }} variant="dialog">
      {/* The size of the Skills gallery it opens over. */}
      <ResponsiveModalContent
        className="h-[92dvh] max-h-[92dvh] sm:max-w-5xl md:h-[min(832px,94vh)] md:max-h-[94vh]"
        classNameWrapperMobile="flex min-h-0 flex-1 flex-col overflow-hidden px-4 pb-4"
        data-testid="skill-form"
      >
        <ResponsiveModalHeader className="shrink-0 gap-1 px-0 text-left md:px-7 md:pr-14 md:pt-6">
          <ResponsiveModalTitle className="font-display text-xl font-title tracking-tight md:text-2xl">
            {skill
              ? intl.formatMessage({ id: "skills.modal.edit_title", defaultMessage: "Edit skill" })
              : intl.formatMessage({ id: "skills.modal.create_title", defaultMessage: "New skill" })}
          </ResponsiveModalTitle>
          <ResponsiveModalDescription>
            {enabled
              ? intl.formatMessage({ id: "skills.modal.description", defaultMessage: "Call it any time with / in the chat." })
              : intl.formatMessage({ id: "skills.modal.description_off", defaultMessage: "Disabled: Postory doesn’t use it. Enable it to use it again." })}
          </ResponsiveModalDescription>
        </ResponsiveModalHeader>
        {/* Keyed by the skill, so each open starts from its own values. */}
        {open && <SkillFields key={skill?.id ?? "new"} skill={skill} onCancel={() => onOpenChange(false)} onSubmit={onSubmit} onDelete={onDelete} onSetEnabled={onSetEnabled} enabled={enabled} onEnabledChange={setToggled} dirtyRef={guard.dirty} savingRef={savingRef} />}
      </ResponsiveModalContent>
    </ResponsiveModal>
    {guard.confirm}
    </>
  );
}

/** A 422 whose validation error names the slug field (an ID-shaped command, schemas/skill.py). */
function isSlugInvalid(err: unknown): boolean {
  if (!(err instanceof ApiError) || err.status !== 422) return false;
  const detail = err.body?.detail;
  return Array.isArray(detail) && detail.some((e) => {
    const loc = (e as { loc?: unknown } | null)?.loc;
    return Array.isArray(loc) && loc[loc.length - 1] === "slug";
  });
}

function Counter({ length, max }: { length: number; max: number }) {
  const intl = useIntl();
  if (length < max * 0.8) return null;
  return (
    <p className={cn("text-right text-xs tabular-nums", length >= max ? "text-wait-text" : "text-muted-foreground")} data-testid="skill-counter">
      {intl.formatMessage(
        { id: "skills.form.counter", defaultMessage: "{count} / {max}" },
        { count: intl.formatNumber(length), max: intl.formatNumber(max) },
      )}
    </p>
  );
}

function SkillFields({ skill, onCancel, onSubmit, onDelete, onSetEnabled, enabled, onEnabledChange, dirtyRef, savingRef }: Omit<SkillFormProps, "open" | "onOpenChange"> & {
  onCancel: () => void;
  enabled: boolean;
  onEnabledChange: (enabled: boolean) => void;
  /** Kept true while closing would lose what was typed, picked or is still uploading (`useDiscardGuard`). */
  dirtyRef: RefObject<boolean>;
  savingRef: RefObject<boolean>;
}) {
  const intl = useIntl();
  const [name, setName] = useState(skill?.name ?? "");
  // A new skill's command follows its name until the user types one of their own.
  const [slug, setSlug] = useState(skill?.slug ?? "");
  const [slugEdited, setSlugEdited] = useState(!!skill);
  const [description, setDescription] = useState(skill?.description ?? "");
  const [instructions, setInstructions] = useState(skill?.instructions ?? "");
  // Its `@slug`s are the elements', put in on every turn.
  const instructionsRef = useRef<HTMLTextAreaElement | null>(null);
  const elements = useComposerElements(true, { message: instructions, setMessage: setInstructions });
  // Video stays as it is on a skill that has it; the form offers it once video exists.
  const [kind, setKind] = useState<SkillKind>(skill?.kind ?? "general");
  // Use automatically: on for a new skill; off, it runs only when called with /.
  const [autoApply, setAutoApply] = useState(skill?.autoApply ?? true);
  const [saving, setSaving] = useState(false);
  const [toggling, setToggling] = useState(false);
  // Its own cover: a library file; null, none (the default's or the drawn one shows).
  const [cover, setCover] = useState<{ assetId: string; url: string } | null>(
    skill?.coverAssetId && skill.coverUrl ? { assetId: skill.coverAssetId, url: skill.coverUrl } : null,
  );
  const [coverError, setCoverError] = useState<string | null>(null);
  const takeCover = (next: { assetId: string; url: string } | null) => {
    setCover(next);
    setCoverError(null);
  };
  const uploads = useLibraryUploads({
    onUploaded: (asset) => takeCover({ assetId: asset.id, url: asset.url }),
    onBatchDone: () => undefined,
  });
  const [slugError, setSlugError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Disable / Enable is saved by itself, so it is no unsaved change.
  const dirty = uploads.busy
    || name !== (skill?.name ?? "")
    || (slugEdited && slug !== (skill?.slug ?? ""))
    || description !== (skill?.description ?? "")
    || instructions !== (skill?.instructions ?? "")
    || kind !== (skill?.kind ?? "general")
    || autoApply !== (skill?.autoApply ?? true)
    || (cover?.assetId ?? null) !== (skill?.coverAssetId ?? null);
  useEffect(() => {
    dirtyRef.current = dirty;
    savingRef.current = saving;
    return () => {
      dirtyRef.current = false;
      savingRef.current = false;
    };
  }, [dirtyRef, savingRef, dirty, saving]);

  const shownSlug = slugEdited ? slug : slugifySkillName(name);
  // A default's command is fixed: the formatter finds the user's Fix & Format by it.
  const slugFixed = !!skill?.isDefault;
  const canSave = !saving && !uploads.busy && name.trim() !== "" && instructions.trim() !== "";

  const kinds = [
    { value: "general", label: intl.formatMessage({ id: "skills.kind.general", defaultMessage: "General" }), hint: intl.formatMessage({ id: "skills.kind.general_hint", defaultMessage: "Text, images and videos" }) },
    { value: "image", label: intl.formatMessage({ id: "skills.kind.image", defaultMessage: "Image" }), hint: intl.formatMessage({ id: "skills.kind.image_hint", defaultMessage: "Images only" }) },
    // AI videos apply general and video skills.
    { value: "video", label: intl.formatMessage({ id: "skills.kind.video", defaultMessage: "Video" }), hint: intl.formatMessage({ id: "skills.kind.video_hint", defaultMessage: "Videos only" }) },
  ];

  const toggleEnabled = async () => {
    if (!onSetEnabled || toggling) return;
    setToggling(true);
    setError(null);
    try {
      await onSetEnabled(!enabled);
      onEnabledChange(!enabled);
      toast.success(enabled
        ? intl.formatMessage({ id: "skills.toast.disabled", defaultMessage: "Skill disabled" })
        : intl.formatMessage({ id: "skills.toast.enabled", defaultMessage: "Skill enabled" }));
    } catch (err) {
      if (!isLimitError(err)) setError(intl.formatMessage({ id: "skills.toast.update_failed", defaultMessage: "Couldn’t save the skill. Try again." }));
    } finally {
      setToggling(false);
    }
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canSave) return;
    setSaving(true);
    setSlugError(null);
    setError(null);
    setCoverError(null);
    const finalSlug = cleanSlug(shownSlug);
    try {
      await onSubmit({
        name: name.trim(),
        // Untouched on a new skill: the server derives it (and finds a free one).
        ...(slugEdited || skill ? (finalSlug ? { slug: finalSlug } : {}) : {}),
        description: description.trim(),
        instructions: instructions.trim(),
        kind,
        autoApply,
        // Untouched: left out, so it stays as it is.
        ...((cover?.assetId ?? null) !== (skill?.coverAssetId ?? null) ? { coverAssetId: cover?.assetId ?? "" } : {}),
      });
    } catch (err) {
      // Its own dialog is open already (services/api.ts).
      if (isLimitError(err)) return;
      // By the refusal's code (back/app/services/skills.py), never its status alone.
      const code = err instanceof ApiError ? err.code : null;
      if (code === "skill_slug_fixed") {
        setSlugError(intl.formatMessage({ id: "skills.form.slug_fixed", defaultMessage: "A default skill’s command can’t change" }));
      } else if (code === "skill_slug_taken") {
        setSlugError(intl.formatMessage({ id: "skills.form.slug_taken", defaultMessage: "Another skill already has this command" }));
      } else if (isSlugInvalid(err)) {
        setSlugError(intl.formatMessage({ id: "skills.form.slug_invalid", defaultMessage: "This command looks like an ID. Pick another." }));
      } else if (code === "skill_cover_unavailable") {
        setCoverError(intl.formatMessage({ id: "skills.cover.gone", defaultMessage: "This image is no longer in Media. Pick another one." }));
      } else if (code === "skill_limit_reached") {
        setError(intl.formatMessage({ id: "skills.form.limit", defaultMessage: "You have the most skills you can keep. Delete one to add another." }));
      } else if (code === "skill_not_found") {
        setError(intl.formatMessage({ id: "skills.form.gone", defaultMessage: "This skill was deleted. Close the form to see your skills." }));
      } else {
        setError(skill
          ? intl.formatMessage({ id: "skills.toast.update_failed", defaultMessage: "Couldn’t save the skill. Try again." })
          : intl.formatMessage({ id: "skills.toast.create_failed", defaultMessage: "Couldn’t create the skill. Try again." }));
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit} className="flex min-h-0 flex-1 flex-col">
      <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto overscroll-contain pt-4 md:px-7 md:pb-4 lg:grid lg:grid-cols-[minmax(0,1fr)_20rem] lg:grid-rows-[minmax(min-content,1fr)] lg:gap-7" data-vaul-no-drag>
        <div className="flex shrink-0 flex-col gap-5 lg:min-h-0">
        <div className="grid gap-5 sm:grid-cols-2">
          <div className="space-y-2">
            <Label htmlFor="skill-name">{intl.formatMessage({ id: "skills.form.name", defaultMessage: "Name" })}</Label>
            <Input
              id="skill-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={intl.formatMessage({ id: "skills.form.name_placeholder", defaultMessage: "e.g. Hook first" })}
              maxLength={SKILL_NAME_MAX}
              autoFocus
              data-testid="skill-name"
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="skill-slug">{intl.formatMessage({ id: "skills.form.slug", defaultMessage: "Command" })}</Label>
            <div className="relative">
              <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 font-mono text-sm text-faint" aria-hidden>/</span>
              <Input
                id="skill-slug"
                value={shownSlug}
                onChange={(e) => {
                  setSlugEdited(true);
                  setSlugError(null);
                  setSlug(cleanSlug(e.target.value, { trim: false }));
                }}
                onBlur={() => slugEdited && setSlug((s) => cleanSlug(s))}
                readOnly={slugFixed}
                aria-describedby={slugFixed ? "skill-slug-fixed" : undefined}
                placeholder={intl.formatMessage({ id: "skills.form.slug_placeholder", defaultMessage: "hook-first" })}
                maxLength={SKILL_SLUG_MAX}
                aria-invalid={slugError ? true : undefined}
                className={cn("pl-6 font-mono", slugFixed && "cursor-default text-muted-foreground")}
                data-testid="skill-slug"
              />
            </div>
            {slugFixed && (
              <p id="skill-slug-fixed" className="text-xs text-muted-foreground" data-testid="skill-slug-fixed">
                {intl.formatMessage({ id: "skills.form.slug_fixed_hint", defaultMessage: "Default skills keep their command" })}
              </p>
            )}
            {slugError && <p className="text-xs text-block-text" role="alert">{slugError}</p>}
          </div>
        </div>
        <div className="space-y-2">
          <Label htmlFor="skill-description">{intl.formatMessage({ id: "skills.form.description", defaultMessage: "When to use" })}</Label>
          <Textarea
            id="skill-description"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder={intl.formatMessage({ id: "skills.form.description_placeholder", defaultMessage: "e.g. When a post needs a stronger opening line" })}
            maxLength={SKILL_DESCRIPTION_MAX}
            rows={2}
            className="h-[79px] min-h-16 resize-y"
            data-testid="skill-description"
          />
          <div className="flex items-start justify-between gap-3">
            <p className="text-xs text-muted-foreground">
              {intl.formatMessage({ id: "skills.form.description_hint", defaultMessage: "Postory uses the skill on its own when a request matches this." })}
            </p>
            <Counter length={description.length} max={SKILL_DESCRIPTION_MAX} />
          </div>
        </div>
        <div className="flex flex-col gap-2 lg:flex-1">
          <Label htmlFor="skill-instructions">{intl.formatMessage({ id: "skills.form.instructions", defaultMessage: "Instructions" })}</Label>
          {/* The box is the field: a see-through textarea over its mirror, so a @slug shows in colour. */}
          <div className="rounded-lg border border-input bg-card transition-all focus-within:border-spot-text focus-within:ring-[3px] focus-within:ring-spot-text/15 [&_textarea]:h-[173px] lg:flex lg:min-h-56 lg:flex-1 lg:flex-col lg:[&>*]:flex-1 lg:[&_textarea]:h-full lg:[&_textarea]:resize-none">
            <SkillTextarea
              textareaRef={instructionsRef}
              elementSlugs={elements.slugs}
              id="skill-instructions"
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder={intl.formatMessage({ id: "skills.form.instructions_placeholder", defaultMessage: "What Postory should do when this skill is on. Type @ for your elements" })}
              maxLength={SKILL_INSTRUCTIONS_MAX}
              rows={6}
              className="block min-h-36 w-full resize-y bg-transparent px-4 py-3 text-base text-foreground outline-none selection:bg-accent selection:text-accent-foreground placeholder:text-muted-foreground md:text-sm"
              data-testid="skill-instructions"
            />
          </div>
          <ElementMenu textareaRef={instructionsRef} items={elements.items} chosenIds={elements.chosenIds} onTextChange={setInstructions} />
          <Counter length={instructions.length} max={SKILL_INSTRUCTIONS_MAX} />
        </div>
        </div>
        <div className="flex shrink-0 flex-col gap-5">
        <SkillCoverField
          skill={{ slug: skill?.slug ?? shownSlug, name, isDefault: !!skill?.isDefault, coverUrl: cover?.url ?? null }}
          uploads={uploads}
          onPicked={(asset) => takeCover({ assetId: asset.id, url: asset.url })}
          onRemove={() => takeCover(null)}
          error={coverError}
          disabled={saving}
        />
        <div className="space-y-2">
          <Label>{intl.formatMessage({ id: "skills.form.kind", defaultMessage: "Type" })}</Label>
          <SegmentGroup
            aria-label={intl.formatMessage({ id: "skills.form.kind", defaultMessage: "Type" })}
            variant="list"
            columns={1}
            value={kind}
            onChange={(value) => setKind(value as SkillKind)}
            options={kinds}
            data-testid="skill-kind-picker"
          />
        </div>
        <div className="flex items-start justify-between gap-4 rounded-xl border border-line2 px-4 py-3">
          <span className="min-w-0">
            <span className="flex items-center gap-1.5">
              <Label htmlFor="skill-auto" className="cursor-pointer text-sm font-medium text-ink">
                {intl.formatMessage({ id: "skills.form.auto", defaultMessage: "Use automatically" })}
              </Label>
              <AutoApplyHelp />
            </span>
            <span className="block text-xs text-muted-foreground" data-testid="skill-auto-hint">
              {intl.formatMessage({ id: "skills.form.auto_hint", defaultMessage: "Off: only when you call it with /" })}
            </span>
          </span>
          <Switch id="skill-auto" checked={autoApply} onCheckedChange={setAutoApply} className="mt-0.5" data-testid="skill-auto-toggle" />
        </div>
        {error && <p className="text-sm text-block-text" role="alert" data-testid="skill-form-error">{error}</p>}
        </div>
      </div>
      <div className="flex shrink-0 flex-col-reverse gap-2 border-t border-line2 pt-3 sm:flex-row sm:justify-end md:px-7 md:py-4">
        {skill && onDelete && (
          <Hint content={skill.isDefault ? intl.formatMessage({ id: "skills.default_no_delete", defaultMessage: "A default skill can’t be deleted. You can disable it instead." }) : null} >
            <Button
              type="button"
              variant="outline"
              onClick={onDelete}
              disabled={skill.isDefault || saving}
              className="text-block-text hover:text-block-text max-sm:w-full"
              data-testid="skill-form-delete"
            >
              <Trash2 className="size-4" />
              {intl.formatMessage({ id: "common.delete", defaultMessage: "Delete" })}
            </Button>
          </Hint>
        )}
        {skill && onSetEnabled && (
          <Button type="button" variant="outline" onClick={() => void toggleEnabled()} disabled={saving} aria-busy={toggling} data-testid="skill-form-enabled">
            {toggling ? <Loader2 className="size-4 animate-spin" /> : enabled ? <Ban className="size-4" /> : <Check className="size-4" />}
            {enabled
              ? intl.formatMessage({ id: "skills.form.disable", defaultMessage: "Disable skill" })
              : intl.formatMessage({ id: "skills.form.enable", defaultMessage: "Enable skill" })}
          </Button>
        )}
        <span className="hidden sm:mr-auto sm:block" aria-hidden />
        <Button type="button" variant="outline" onClick={onCancel} disabled={saving}>
          {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
        </Button>
        <Button type="submit" variant="accent" disabled={!canSave} data-testid="skill-save">
          {saving && <Loader2 className="size-4 animate-spin" />}
          {skill
            ? intl.formatMessage({ id: "skills.form.save", defaultMessage: "Save" })
            : intl.formatMessage({ id: "skills.create", defaultMessage: "Create skill" })}
        </Button>
      </div>
    </form>
  );
}
