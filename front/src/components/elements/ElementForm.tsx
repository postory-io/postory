"use client";

import { useEffect, useId, useMemo, useRef, useState, type RefObject } from "react";
import { Loader2, Trash2 } from "lucide-react";
import { useIntl } from "react-intl";

import { useLibraryUploads } from "@/components/media/useLibraryUploads";
import { SkillTextarea } from "@/components/skills/InlineSkillText";
import { SkillSlashMenu } from "@/components/skills/SkillSlashMenu";
import { typedSkills } from "@/components/skills/skillText";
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
import { cn } from "@/lib/utils";
import { isLimitError } from "@/services/apiEvents";
import { ApiError } from "@/services/api";
import type { MediaAsset } from "@/services/mediaLibrary";
import {
  ELEMENT_NAME_MAX,
  ELEMENT_SLUG_MAX,
  ELEMENT_TEXT_MAX,
  PHOTO_ONLY_CATEGORIES,
  VOICE_SAMPLE_MAX_SECONDS,
  VOICE_SAMPLE_MIN_SECONDS,
  type ElementCategory,
  type ElementDraft,
  type ElementFile,
  type Element,
} from "@/types/elements";
import type { Skill } from "@/types/skill";

import { CategoryField } from "./ElementCategoryField";
import { categoryCopy, categoryPrompts } from "./elementCategories";
import { ElementImagesField } from "./ElementImagesField";
import { ElementLinksField, linkKinds, type ElementLinkErrors, type ElementLinks } from "./ElementLinksField";
import { cleanElementSlug, slugifyElementName } from "./elementText";
import { assetFile, sameFiles, withAssets } from "./elementFiles";
import { freeSlug, useConnectorSlugs } from "./useConnectorSlugs";
import { VoiceSampleField, voiceSampleRefusal } from "./VoiceSampleField";

/** What a new element starts from: an example's name and category, a photo it is made from. */
export interface ElementFormStart {
  name?: string;
  /** A text example's words, ready to save or change. */
  text?: string;
  /** Applies once it has a file; with none it is a text. */
  category?: ElementCategory;
  files?: ElementFile[];
  /** Open the device's file picker at once ("Create from a photo"). */
  pickFile?: boolean;
}

interface ElementFormProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The item being edited; null creates one. */
  item: Element | null;
  start?: ElementFormStart;
  /** The user's skills that are on: the text's `/` menu. */
  skills: Skill[];
  /** Every slug the user's elements hold: a new one steps past them as the server does. */
  takenSlugs?: ReadonlySet<string>;
  /** The user's elements: a character's voice, places and props, whose a voice, a place or a prop is, are picked from them. */
  elements: Element[];
  /** Saves the draft; a refusal (a taken command, the limit) is thrown and said in the form. */
  onSubmit: (draft: ElementDraft) => Promise<void>;
  /** Asks to delete the item being edited (the caller confirms). */
  onDelete?: () => void;
  /** The form closed: where the focus goes when what opened it is gone. */
  onCloseAutoFocus?: () => void;
}

/** Create or edit an element — one form for both. */
export function ElementForm({ open, onOpenChange, item, start, skills, takenSlugs, elements, onSubmit, onDelete, onCloseAutoFocus }: ElementFormProps) {
  const intl = useIntl();
  const guard = useDiscardGuard(onOpenChange);
  return (
    <>
    <ResponsiveModal open={open} onOpenChange={guard.onOpenChange} variant="dialog">
      <ResponsiveModalContent className="md:max-w-xl" data-testid="element-form" onCloseAutoFocus={onCloseAutoFocus}>
        <ResponsiveModalHeader className="px-0 text-left md:px-6 md:pt-6">
          <ResponsiveModalTitle className="text-lg">
            {item
              ? intl.formatMessage({ id: "elements.modal.edit_title", defaultMessage: "Edit element" })
              : intl.formatMessage({ id: "elements.new", defaultMessage: "New element" })}
          </ResponsiveModalTitle>
          <ResponsiveModalDescription>
            {intl.formatMessage({ id: "elements.modal.description", defaultMessage: "A character, product, scene, your brand or anything you reuse." })}
          </ResponsiveModalDescription>
        </ResponsiveModalHeader>
        {/* Keyed by the item, so each open starts from its own values. */}
        {open && (
          <ElementFields
            key={item?.id ?? "new"}
            item={item}
            start={start}
            skills={skills}
            takenSlugs={takenSlugs}
            elements={elements}
            onCancel={() => onOpenChange(false)}
            onSubmit={onSubmit}
            onDelete={onDelete}
            dirtyRef={guard.dirty}
          />
        )}
      </ResponsiveModalContent>
    </ResponsiveModal>
    {guard.confirm}
    </>
  );
}

/** Whether a 422's validation error names the slug field (an ID-shaped command, schemas/element.py). */
function isSlugInvalid(err: unknown): boolean {
  if (!(err instanceof ApiError) || err.status !== 422) return false;
  const detail = err.body?.detail;
  return Array.isArray(detail) && detail.some((e) => {
    const loc = (e as { loc?: unknown } | null)?.loc;
    return Array.isArray(loc) && loc[loc.length - 1] === "slug";
  });
}

interface FieldErrors extends ElementLinkErrors {
  slug?: string;
  category?: string;
  text?: string;
  images?: string;
  form?: string;
}

const NO_SLUGS: ReadonlySet<string> = new Set();

/** The same ids, in any order. */
const sameIds = (a: string[], b: string[]) => a.length === b.length && a.every((id) => b.includes(id));

export interface ElementFieldsProps {
  item: Element | null;
  start?: ElementFormStart;
  skills: Skill[];
  takenSlugs?: ReadonlySet<string>;
  /** The user's elements: the links' options. */
  elements: Element[];
  onCancel: () => void;
  onSubmit: (draft: ElementDraft) => Promise<void>;
  onDelete?: () => void;
  /** Kept true while closing would lose what was typed, picked or is still uploading (`useDiscardGuard`). */
  dirtyRef?: RefObject<boolean>;
}

/** The form's fields and buttons, for the element dialog and the Add as element dialog. */
export function ElementFields({ item, start, skills, takenSlugs = NO_SLUGS, elements, onCancel, onSubmit, onDelete, dirtyRef }: ElementFieldsProps) {
  const intl = useIntl();
  const reasonId = useId();
  const [name, setName] = useState(item?.name ?? start?.name ?? "");
  // A new item's command follows its name until the user types one of their own.
  const [slug, setSlug] = useState(item?.slug ?? "");
  const [slugEdited, setSlugEdited] = useState(!!item);
  const [text, setText] = useState(item?.text ?? start?.text ?? "");
  const [images, setImages] = useState<ElementFile[]>(item?.images ?? start?.files ?? []);
  // Always the user's to pick; a new one opened from a category's tab or example starts on it.
  const [category, setCategory] = useState<ElementCategory | null>(item?.category ?? start?.category ?? null);
  // Its links: only those its category takes are shown and sent.
  const savedLinks = useMemo<ElementLinks>(() => ({
    voice: item?.voice?.id ?? "",
    locations: item?.locations.map((link) => link.id) ?? [],
    props: item?.props.map((link) => link.id) ?? [],
    characters: item?.characters.map((link) => link.id) ?? [],
  }), [item]);
  const [links, setLinks] = useState<ElementLinks>(savedLinks);
  const [saving, setSaving] = useState(false);
  const [errors, setErrors] = useState<FieldErrors>({});
  const textRef = useRef<HTMLTextAreaElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);

  // "Create from a photo": the device's picker at once, still inside the click that opened the form.
  useEffect(() => {
    if (start?.pickFile) fileRef.current?.click();
  }, [start?.pickFile]);

  const addAssets = (assets: MediaAsset[]) => {
    // A voice keeps one sample: a new one takes the old one's place; one it can't take is said.
    if (category === "voice") {
      const sample = assets.find((asset) => asset.media_type === "audio");
      const refusal = sample ? voiceSampleRefusal(sample, intl) : null;
      if (sample && !refusal) setImages((prev) => [...prev.filter((image) => image.mediaType !== "audio"), assetFile(sample)]);
      setErrors((prev) => ({ ...prev, text: undefined, category: undefined, images: refusal ?? undefined }));
      return;
    }
    const twice = assets.some((asset) => images.some((image) => image.assetId === asset.id));
    setImages((prev) => withAssets(prev, assets));
    setErrors((prev) => ({
      ...prev,
      text: undefined,
      images: twice ? intl.formatMessage({ id: "elements.images.twice", defaultMessage: "That file is already here" }) : undefined,
    }));
  };
  const uploads = useLibraryUploads({ onUploaded: (asset) => addAssets([asset]), onBatchDone: () => undefined });

  const dirty = !saving && (uploads.busy
    || name !== (item?.name ?? start?.name ?? "")
    || (slugEdited && slug !== (item?.slug ?? ""))
    || text !== (item?.text ?? start?.text ?? "")
    || !sameFiles(images, item?.images ?? start?.files ?? [])
    || category !== (item?.category ?? start?.category ?? null)
    || links.voice !== savedLinks.voice
    || !(["locations", "props", "characters"] as const).every((kind) => sameIds(links[kind], savedLinks[kind])));
  useEffect(() => {
    if (!dirtyRef) return;
    dirtyRef.current = dirty;
    return () => { dirtyRef.current = false; };
  }, [dirtyRef, dirty]);

  const slugs = useMemo(() => new Set(skills.map((s) => s.slug)), [skills]);
  const typed = useMemo(() => typedSkills(text, skills, { max: Infinity }), [text, skills]);
  const connectorSlugs = useConnectorSlugs(true);

  // The command as it will be saved: a derived one steps past the user's other elements and the
  // connectors (`notion` → `notion-2`, as the server does); a typed one is refused here if taken.
  const takenBy = (value: string) => value !== item?.slug && (takenSlugs.has(value) || connectorSlugs.has(value));
  const base = slugEdited ? cleanElementSlug(slug) : slugifyElementName(name);
  const savedSlug = slugEdited ? base : freeSlug(base, takenBy, ELEMENT_SLUG_MAX);
  const typedTaken = slugEdited && !!base && takenBy(base);
  const shownSlug = slugEdited ? slug : savedSlug;

  const effectiveCategory = category;
  const prompts = categoryPrompts(intl, effectiveCategory);
  // A character, prop or location keeps photos only (back/app/models/element.py PHOTO_ONLY).
  const hasVideo = images.some((image) => image.mediaType === "video");
  const photosOnly = effectiveCategory !== null && PHOTO_ONLY_CATEGORIES.includes(effectiveCategory);
  const photosOnlyReason = photosOnly
    ? intl.formatMessage(
        { id: "elements.form.photos_only", defaultMessage: "A {category} takes photos only. To keep a video, make it Brand or Other." },
        { category: categoryCopy(intl, effectiveCategory).label.toLowerCase() },
      )
    : null;
  // Only a voice keeps audio, and a voice keeps no photo or video (back/app/services/elements.py `_require_kinds`);
  // a deleted file is no file.
  const isVoice = effectiveCategory === "voice";
  const audioOnlyVoice = intl.formatMessage({ id: "elements.form.voice_audio_only", defaultMessage: "A voice keeps one audio sample, no photos or videos. Remove them, or pick another category." });
  const audioNotAllowed = intl.formatMessage({ id: "elements.form.audio_voice_only", defaultMessage: "Only a voice keeps audio. Remove the sample, or make it Voice." });
  const kindsReason = isVoice
    ? images.some((image) => image.available && image.mediaType !== "audio") ? audioOnlyVoice : null
    : effectiveCategory !== null && images.some((image) => image.available && image.mediaType === "audio") ? audioNotAllowed : null;

  const blockedReason = uploads.busy
    ? intl.formatMessage({ id: "elements.form.wait_upload", defaultMessage: "Wait for the upload to finish" })
    : name.trim() === ""
      ? intl.formatMessage({ id: "elements.form.need_name", defaultMessage: "Add a name" })
      : text.trim() === "" && images.length === 0
        ? intl.formatMessage({ id: "elements.form.empty", defaultMessage: "Add text or a file" })
        : effectiveCategory === null
          ? intl.formatMessage({ id: "elements.form.need_category", defaultMessage: "Pick a category" })
          : photosOnly && hasVideo
            ? photosOnlyReason
            : kindsReason
            ? kindsReason
            : typedTaken
            ? intl.formatMessage({ id: "elements.form.need_slug", defaultMessage: "Pick another command" })
            : null;
  const canSave = !saving && blockedReason === null;

  const changeSlug = (value: string) => {
    setSlugEdited(true);
    setSlug(cleanElementSlug(value, { trim: false }));
    // A digit first is dropped (@50 names nothing): the field says why.
    const digitFirst = /^[@$]?\d/.test(value.trim());
    setErrors((prev) => ({
      ...prev,
      slug: digitFirst ? intl.formatMessage({ id: "elements.form.slug_letter", defaultMessage: "A command starts with a letter" }) : undefined,
    }));
  };

  const changeImages = (next: ElementFile[]) => {
    setImages(next);
    setErrors((prev) => ({ ...prev, images: undefined, category: undefined }));
  };

  /** The links its category takes: a new item sends those set, an edit only those changed ("" unlinks a voice). */
  const linksDraft = (): Pick<ElementDraft, "voice" | "locations" | "props" | "characters"> => {
    const draft: Pick<ElementDraft, "voice" | "locations" | "props" | "characters"> = {};
    for (const kind of linkKinds(effectiveCategory)) {
      if (kind === "voice") {
        if (item ? links.voice !== savedLinks.voice : links.voice) draft.voice = links.voice;
      } else if (item ? !sameIds(links[kind], savedLinks[kind]) : links[kind].length > 0) {
        draft[kind] = links[kind];
      }
    }
    return draft;
  };

  /** A link the server refused, said at its field by the element's name when the list has it. */
  const linkRefusal = (err: ApiError): FieldErrors => {
    const field = err.body?.field;
    const ref = err.body?.ref;
    const kind = field === "voice" || field === "locations" || field === "props" || field === "characters" ? field : null;
    const named = typeof ref === "string" ? elements.find((one) => one.id === ref || one.slug === ref) : undefined;
    const message = named
      ? intl.formatMessage({ id: "elements.form.link_invalid_named", defaultMessage: "@{slug} can’t be linked here. Remove it and save again." }, { slug: named.slug })
      : intl.formatMessage({ id: "elements.form.link_invalid", defaultMessage: "One of these can’t be linked here. Change it and save again." });
    return kind ? { [kind]: message } : { form: message };
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canSave) return;
    setSaving(true);
    setErrors({});
    const finalSlug = cleanElementSlug(shownSlug);
    try {
      await onSubmit({
        name: name.trim(),
        // Untouched on a new item: the server derives it (and steps it as shown).
        ...(slugEdited && finalSlug ? { slug: finalSlug } : {}),
        text: text.trim(),
        ...(effectiveCategory ? { category: effectiveCategory } : {}),
        // Untouched on an edit: kept as they are, a deleted file's place too.
        ...(item && sameFiles(images, item.images) ? {} : { assetIds: images.map((image) => image.assetId) }),
        ...linksDraft(),
      });
    } catch (err) {
      // By the refusal's code (back/app/services/elements.py), never its status alone.
      // The limit dialog is already open for a plan limit.
      if (isLimitError(err)) return;
      const code = err instanceof ApiError ? err.code : null;
      if (code === "element_slug_taken_by_connector") {
        setErrors({ slug: intl.formatMessage({ id: "elements.form.slug_connector", defaultMessage: "A connector already uses this command. Pick another." }) });
      } else if (code === "element_slug_taken") {
        setErrors({ slug: intl.formatMessage({ id: "elements.form.slug_taken", defaultMessage: "Another element already has this command" }) });
      } else if (isSlugInvalid(err)) {
        setErrors({ slug: intl.formatMessage({ id: "elements.form.slug_invalid", defaultMessage: "This command can’t be used. Pick another." }) });
      } else if (code === "element_category_required") {
        setErrors({ category: intl.formatMessage({ id: "elements.form.category_required", defaultMessage: "Pick a category for an element with files" }) });
      } else if (code === "element_video_not_allowed") {
        setErrors({ category: photosOnlyReason ?? intl.formatMessage({ id: "elements.form.photos_only_any", defaultMessage: "A character, prop or location takes photos only. To keep a video, make it Brand or Other." }) });
      } else if (code === "element_audio_not_allowed") {
        setErrors({ category: audioNotAllowed });
      } else if (code === "element_voice_sample") {
        setErrors({
          images: intl.formatMessage(
            { id: "elements.form.voice_sample", defaultMessage: "A voice keeps one audio sample: an MP3 or WAV of {least}–{most} seconds." },
            { least: VOICE_SAMPLE_MIN_SECONDS, most: VOICE_SAMPLE_MAX_SECONDS },
          ),
        });
      } else if (code === "element_link_invalid" && err instanceof ApiError) {
        setErrors(linkRefusal(err));
      } else if (code === "element_empty") {
        setErrors({ text: intl.formatMessage({ id: "elements.form.empty", defaultMessage: "Add text or a file" }) });
      } else if (code === "element_asset_unavailable") {
        setErrors({ images: intl.formatMessage({ id: "elements.form.image_gone", defaultMessage: "A file is no longer in Media. Remove it and save again." }) });
      } else if (code === "element_limit_reached") {
        setErrors({ form: intl.formatMessage({ id: "elements.form.limit", defaultMessage: "You have as many elements as you can keep. Delete one to add another." }) });
      } else if (code === "element_not_found") {
        setErrors({ form: intl.formatMessage({ id: "elements.form.gone", defaultMessage: "This element was deleted. Close the form to see your elements." }) });
      } else {
        setErrors({
          form: item
            ? intl.formatMessage({ id: "elements.toast.update_failed", defaultMessage: "Couldn’t save the element. Try again." })
            : intl.formatMessage({ id: "elements.toast.create_failed", defaultMessage: "Couldn’t create the element. Try again." }),
        });
      }
    } finally {
      setSaving(false);
    }
  };

  const slugError = errors.slug ?? (typedTaken
    ? intl.formatMessage({ id: "elements.form.slug_in_use", defaultMessage: "@{slug} is taken by another element or a connector. Pick another." }, { slug: base })
    : undefined);
  const slugNote = slugError
    ? null
    : !slugEdited && savedSlug && savedSlug !== base
      ? intl.formatMessage({ id: "elements.form.slug_stepped", defaultMessage: "@{taken} is taken, so this one is @{slug}" }, { taken: base, slug: savedSlug })
      : savedSlug
        ? intl.formatMessage({ id: "elements.form.slug_use", defaultMessage: "Type @{slug} in a chat to use it" }, { slug: savedSlug })
        : null;

  return (
    <form onSubmit={submit} className="flex min-h-0 flex-1 flex-col">
      <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto pt-4 md:px-6">
        <CategoryField
          value={effectiveCategory}
          hasVideo={hasVideo}
          error={errors.category ?? (photosOnly && hasVideo ? photosOnlyReason ?? undefined : kindsReason ?? undefined)}
          onChange={(value) => {
            setCategory(value);
            setErrors((prev) => ({ ...prev, category: undefined }));
          }}
        />
        <div className="grid gap-5 sm:grid-cols-2">
          <div className="space-y-2">
            <Label htmlFor="element-name">{intl.formatMessage({ id: "elements.form.name", defaultMessage: "Name" })}</Label>
            <Input
              id="element-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={prompts.name}
              maxLength={ELEMENT_NAME_MAX}
              autoFocus={!start?.name && !start?.pickFile}
              data-testid="element-name"
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="element-slug">{intl.formatMessage({ id: "elements.form.slug", defaultMessage: "Command" })}</Label>
            <div className="relative">
              <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 font-mono text-sm text-faint" aria-hidden>@</span>
              <Input
                id="element-slug"
                value={shownSlug}
                onChange={(e) => changeSlug(e.target.value)}
                onBlur={() => slugEdited && setSlug((s) => cleanElementSlug(s))}
                placeholder={prompts.slug}
                maxLength={ELEMENT_SLUG_MAX}
                aria-invalid={slugError ? true : undefined}
                aria-describedby="element-slug-note"
                className="pl-6 font-mono"
                data-testid="element-slug"
              />
            </div>
            {slugError ? (
              <p id="element-slug-note" className="text-xs text-block-text" role="alert" data-testid="element-slug-error">{slugError}</p>
            ) : slugNote ? (
              <p id="element-slug-note" className="text-xs text-muted-foreground [overflow-wrap:anywhere]" data-testid="element-slug-note">{slugNote}</p>
            ) : null}
          </div>
        </div>
        {isVoice ? (
          <VoiceSampleField
            files={images}
            onChange={changeImages}
            uploads={uploads}
            onPicked={addAssets}
            error={errors.images}
            fileRef={fileRef}
            hint={prompts.files}
          />
        ) : (
          <ElementImagesField
            images={images}
            onChange={changeImages}
            uploads={uploads}
            onPicked={addAssets}
            error={errors.images}
            fileRef={fileRef}
            photosOnly={photosOnlyReason}
            hint={prompts.files}
            name={name}
          />
        )}
        <ElementLinksField
          category={effectiveCategory}
          elements={elements}
          selfId={item?.id}
          value={links}
          errors={errors}
          onChange={(next) => {
            setLinks(next);
            setErrors((prev) => ({ ...prev, voice: undefined, locations: undefined, props: undefined, characters: undefined }));
          }}
        />
        <div className="space-y-2">
          <Label htmlFor="element-text">{intl.formatMessage({ id: "elements.form.text", defaultMessage: "Text" })}</Label>
          {/* The box is the field: a see-through textarea over its mirror, so a /skill shows in colour. */}
          <div
            className={cn(
              "rounded-lg border border-input bg-card transition-all focus-within:border-spot-text focus-within:ring-[3px] focus-within:ring-spot-text/15",
              errors.text && "border-destructive",
            )}
          >
            <SkillTextarea
              textareaRef={textRef}
              slugs={slugs}
              id="element-text"
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                setErrors((prev) => ({ ...prev, text: undefined }));
              }}
              placeholder={prompts.text}
              maxLength={ELEMENT_TEXT_MAX}
              rows={4}
              autoFocus={!!start?.name && !start?.pickFile}
              aria-invalid={errors.text ? true : undefined}
              aria-describedby="element-text-hint"
              className="block min-h-28 w-full resize-none bg-transparent px-4 py-3 text-base text-foreground outline-none placeholder:text-muted-foreground md:text-sm"
              data-testid="element-text"
            />
          </div>
          <div className="flex items-start justify-between gap-3">
            {errors.text ? (
              <p id="element-text-hint" className="text-xs text-block-text" role="alert">{errors.text}</p>
            ) : skills.length > 0 ? (
              // A `/skill` in an element's text is applied with it wherever it is used (element_text.py).
              <p id="element-text-hint" className="text-xs text-muted-foreground">
                {intl.formatMessage({ id: "elements.form.text_hint", defaultMessage: "Type / to add one of your skills to it" })}
              </p>
            ) : <span id="element-text-hint" />}
            {text.length >= ELEMENT_TEXT_MAX * 0.8 && (
              <p
                className={cn("text-right text-xs tabular-nums", text.length >= ELEMENT_TEXT_MAX ? "text-wait-text" : "text-muted-foreground")}
                data-testid="element-counter"
              >
                {intl.formatMessage(
                  { id: "elements.form.counter", defaultMessage: "{count} / {max}" },
                  { count: intl.formatNumber(text.length), max: intl.formatNumber(ELEMENT_TEXT_MAX) },
                )}
              </p>
            )}
          </div>
          <SkillSlashMenu
            textareaRef={textRef}
            skills={skills}
            chosenIds={typed.map((s) => s.id)}
            onPick={() => true}
            onTextChange={setText}
          />
        </div>
        {errors.form && <p className="text-sm text-block-text" role="alert" data-testid="element-form-error">{errors.form}</p>}
      </div>
      <div className="flex flex-col-reverse gap-2 pt-5 sm:flex-row sm:items-center sm:justify-end md:px-6 md:pb-6">
        {item && onDelete && (
          <Button
            type="button"
            variant="outline"
            onClick={onDelete}
            disabled={saving}
            className="text-block-text hover:text-block-text sm:mr-auto"
            data-testid="element-form-delete"
          >
            <Trash2 className="size-4" />
            {intl.formatMessage({ id: "common.delete", defaultMessage: "Delete" })}
          </Button>
        )}
        {blockedReason && !saving && (
          <p id={reasonId} className="text-center text-xs text-muted-foreground sm:text-right" data-testid="element-save-reason">
            {blockedReason}
          </p>
        )}
        <Button type="button" variant="outline" onClick={onCancel} disabled={saving}>
          {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
        </Button>
        <Button
          type="submit"
          variant="accent"
          disabled={!canSave}
          aria-describedby={blockedReason ? reasonId : undefined}
          data-testid="element-save"
        >
          {saving && <Loader2 className="size-4 animate-spin" />}
          {item
            ? intl.formatMessage({ id: "elements.form.save", defaultMessage: "Save" })
            : intl.formatMessage({ id: "elements.form.create", defaultMessage: "Create element" })}
        </Button>
      </div>
    </form>
  );
}
