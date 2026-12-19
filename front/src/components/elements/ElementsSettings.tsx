"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { ImagePlus, Loader2, Plus, RotateCw, SearchX, Type } from "lucide-react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { ElementsIcon } from "@/components/layout/app-nav";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { PlanCapNote } from "@/components/billing/plans/PlanCapNote";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { useAccessState } from "@/hooks/useAccessState";
import { useElements } from "@/hooks/useElements";
import { useSkills } from "@/hooks/useSkills";
import { isLimitError } from "@/services/apiEvents";
import { ApiError } from "@/services/api";
import { ELEMENT_NAME_MAX, type ElementCategory, type ElementDraft, type Element } from "@/types/elements";

import { CATEGORY_ICON } from "./elementCategories";
import { ALL_CATEGORIES, ElementFilters, filterElements, type CategoryFilter } from "./ElementFilters";
import { ElementCategoryEmpty } from "./ElementCategoryEmpty";
import { ElementDeleteDialog } from "./ElementDeleteDialog";
import { ElementForm, type ElementFormStart } from "./ElementForm";
import { toastElementSaved, trackElementCreated } from "./elementSaved";
import { ElementTile } from "./ElementTile";

/** What the form is open on: an item, or a new one (an example's name and category, a photo to pick). */
type Editing = { item: Element } | { item: null; start: ElementFormStart };

/**
 * Settings → Elements: a gallery like Skills — the categories, a search and a tile
 * per element with its cover — of the characters, products, places, brand and texts the user puts in
 * a chat with `@slug`. A tile edits its element.
 */
export function ElementsSettings() {
  const intl = useIntl();
  const { items, limit, isLoading, loaded, failed, create, update, remove, refresh } = useElements();
  const { skills } = useSkills();
  const { planFirst } = useAccessState();
  // Only the skills that are on count, as in the chat.
  const onSkills = useMemo(() => skills.filter((s) => s.enabled), [skills]);
  const takenSlugs = useMemo(() => new Set(items.map((item) => item.slug)), [items]);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [deleting, setDeleting] = useState<Element | null>(null);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<CategoryFilter>(ALL_CATEGORIES);

  const addRef = useRef<HTMLButtonElement>(null);
  const retryRef = useRef<HTMLButtonElement>(null);
  /** What was used is gone (a deleted tile, the empty state's button): the focus goes to what adds an item, never to the page. */
  const keepFocus = () => {
    setTimeout(() => {
      const active = document.activeElement;
      if (active && active !== document.body) return;
      (addRef.current ?? retryRef.current)?.focus();
    }, 0);
  };

  const atLimit = items.length >= limit;
  const found = filterElements(items, category, query);

  // ?edit=<id> (the pencil in the chat's popup) opens that item's editor once the list loads.
  const editParamDone = useRef(false);
  useEffect(() => {
    if (editParamDone.current || !loaded) return;
    editParamDone.current = true;
    const id = new URLSearchParams(window.location.search).get("edit");
    const item = id ? items.find((i) => i.id === id) : undefined;
    if (item) void Promise.resolve().then(() => setEditing({ item }));
    // Dropped from the address, so a reload after closing the editor does not open it again.
    if (id) window.history.replaceState(window.history.state, "", window.location.pathname);
  }, [loaded, items]);

  // A refusal is thrown back to the form, which says it.
  const save = async (draft: ElementDraft) => {
    if (editing?.item) {
      toastElementSaved(intl, editing.item, await update(editing.item.id, draft));
    } else {
      const item = await create(draft);
      trackElementCreated(item, "settings");
      toast.success(intl.formatMessage({ id: "elements.toast.created", defaultMessage: "Element created" }));
      // A search or a category the new item does not match would hide it.
      setQuery("");
      setCategory(ALL_CATEGORIES);
    }
    setEditing(null);
  };

  /** The same item under "<name> Copy": a new command from the server, with the pictures still in Media. */
  const duplicate = async (item: Element) => {
    const copyName = (name: string) =>
      intl.formatMessage({ id: "elements.copy_name", defaultMessage: "{name} Copy" }, { name });
    const room = ELEMENT_NAME_MAX - copyName("").length;
    try {
      await create({
        name: copyName(item.name.slice(0, room).trimEnd()),
        text: item.text,
        category: item.category,
        assetIds: item.images.filter((image) => image.available).map((image) => image.assetId),
        // A character's copy speaks in its voice and keeps its places and props; who a voice, a place or a prop belongs to stays the original's.
        ...(item.category === "character" && item.voice ? { voice: item.voice.id } : {}),
        ...(item.category === "character" && item.locations.length > 0 ? { locations: item.locations.map((link) => link.id) } : {}),
        ...(item.category === "character" && item.props.length > 0 ? { props: item.props.map((link) => link.id) } : {}),
      });
      toast.success(intl.formatMessage({ id: "elements.toast.duplicated", defaultMessage: "Element duplicated" }));
    } catch (err) {
      // The limit dialog is already open for a plan limit.
      if (isLimitError(err)) return;
      const code = err instanceof ApiError ? err.code : null;
      if (code === "element_limit_reached") {
        toast.error(intl.formatMessage({ id: "elements.form.limit", defaultMessage: "You have as many elements as you can keep. Delete one to add another." }));
      } else if (code === "element_empty") {
        toast.error(intl.formatMessage({ id: "elements.toast.duplicate_empty", defaultMessage: "Nothing to copy: this element’s files were deleted from Media." }));
      } else {
        toast.error(intl.formatMessage({ id: "elements.toast.duplicate_failed", defaultMessage: "Couldn’t duplicate the element. Try again." }));
      }
    }
  };

  const startNew = (start: ElementFormStart = {}) => { if (!planFirst()) setEditing({ item: null, start }); };

  const newButton = (
    <Button ref={addRef} variant="accent" size="sm" onClick={() => startNew(category === ALL_CATEGORIES ? {} : { category })} disabled={atLimit} data-testid="element-create">
      <Plus className="size-4" />
      {intl.formatMessage({ id: "elements.new", defaultMessage: "New element" })}
    </Button>
  );

  // One example per category: each opens the form with its name; a visual one asks for its photo first.
  const examples: { label: string; category: ElementCategory; text?: string }[] = [
    { label: intl.formatMessage({ id: "elements.example.character", defaultMessage: "Mia, our mascot" }), category: "character" },
    { label: intl.formatMessage({ id: "elements.example.prop", defaultMessage: "Our coffee mug" }), category: "prop" },
    { label: intl.formatMessage({ id: "elements.example.location", defaultMessage: "The studio" }), category: "location" },
    { label: intl.formatMessage({ id: "elements.example.brand", defaultMessage: "Logo & colors" }), category: "brand" },
    { label: intl.formatMessage({ id: "elements.example.voice", defaultMessage: "Maya's voice" }), category: "voice" },
    {
      label: intl.formatMessage({ id: "elements.example.text", defaultMessage: "Summer sale CTA" }), category: "other",
      text: intl.formatMessage({ id: "elements.example.text_body", defaultMessage: "Summer sale: 20% off everything until Sunday. Link in bio." }),
    },
  ];

  return (
    <SettingsSection
      title={intl.formatMessage({ id: "settings.tabs.elements", defaultMessage: "Elements" })}
      description={
        <>
          <p className="max-w-2xl text-balance">
            {intl.formatMessage({
              id: "elements.page.description",
              defaultMessage: "Characters, products, scenes, your brand and anything you reuse. Type @ in the chat to use one.",
            })}
          </p>
          {atLimit && (
            <div className="mt-2">
              <PlanCapNote
                metric="elements"
                testId="element-limit"
                full={intl.formatMessage(
                  { id: "elements.limit_reached", defaultMessage: "{max} of {max} elements. Delete one to add another." },
                  { max: limit },
                )}
              />
            </div>
          )}
        </>
      }
      actions={!isLoading && items.length > 0 ? newButton : undefined}
    >
      {isLoading ? (
        <div className="flex items-center justify-center py-12">
          <Loader2 className="size-6 animate-spin text-muted-foreground" />
        </div>
      ) : failed ? (
        <EmptyState
          icon={ElementsIcon}
          size="compact"
          title={intl.formatMessage({ id: "elements.load_failed", defaultMessage: "Couldn’t load your elements" })}
          action={
            <Button ref={retryRef} variant="outline" size="sm" onClick={() => void refresh().then(keepFocus)}>
              <RotateCw className="size-3.5" />
              {intl.formatMessage({ id: "elements.retry", defaultMessage: "Retry" })}
            </Button>
          }
          data-testid="element-failed"
        />
      ) : items.length === 0 ? (
        <EmptyState
          icon={ElementsIcon}
          title={intl.formatMessage({ id: "elements.empty_title", defaultMessage: "No elements yet" })}
          description={intl.formatMessage({
            id: "elements.empty_description",
            defaultMessage: "Your characters, products, places, brand, voices and texts, saved once. Type @ and a name in any chat to put one in a post, image or video.",
          })}
          action={
            <div className="flex flex-col items-center gap-6">
              <div className="flex flex-wrap justify-center gap-2">
                <Button ref={addRef} variant="accent" onClick={() => startNew({ pickFile: true })} data-testid="element-create-photo">
                  <ImagePlus className="size-4" />
                  {intl.formatMessage({ id: "elements.create_from_photo", defaultMessage: "Create from a photo" })}
                </Button>
                <Button variant="outline" onClick={() => startNew({ category: "other" })} data-testid="element-create-text">
                  <Type className="size-4" />
                  {intl.formatMessage({ id: "elements.create_text", defaultMessage: "New text element" })}
                </Button>
              </div>
              <div className="flex flex-col items-center gap-2">
                <p className="text-xs text-muted-foreground">
                  {intl.formatMessage({ id: "elements.examples", defaultMessage: "Or start from an example" })}
                </p>
                <div className="flex flex-wrap justify-center gap-2" role="group" aria-label={intl.formatMessage({ id: "elements.examples", defaultMessage: "Or start from an example" })}>
                  {examples.map(({ label, category: kind, text: exampleText }) => {
                    const Icon = CATEGORY_ICON[kind];
                    return (
                      <Button
                        key={kind}
                        variant="pill"
                        size="sm"
                        onClick={() => startNew({ name: label, category: kind, text: exampleText, pickFile: kind !== "other" })}
                        data-testid="element-example"
                        data-category={kind}
                      >
                        <Icon className="size-3.5" aria-hidden />
                        {label}
                      </Button>
                    );
                  })}
                </div>
              </div>
            </div>
          }
          data-testid="element-empty"
        />
      ) : (
        <div className="space-y-5">
          <ElementFilters category={category} onCategory={setCategory} query={query} onQuery={setQuery} />
          {found.length === 0 && !query.trim() && category !== ALL_CATEGORIES ? (
            <ElementCategoryEmpty category={category} onNew={() => startNew({ category })} disabled={atLimit} data-testid="element-category-empty" />
          ) : found.length === 0 ? (
            <EmptyState
              icon={SearchX}
              size="compact"
              title={intl.formatMessage({ id: "elements.no_match", defaultMessage: "Nothing matches “{query}”" }, { query: query.trim() })}
              action={(
                <Button variant="outline" size="sm" onClick={() => { setQuery(""); setCategory(ALL_CATEGORIES); }}>
                  {intl.formatMessage({ id: "elements.show_all", defaultMessage: "Show all elements" })}
                </Button>
              )}
              data-testid="element-no-match"
            />
          ) : (
            <div className="@container">
              <div className="grid grid-cols-1 gap-4 @lg:grid-cols-2 @3xl:grid-cols-3" data-testid="element-grid">
                {found.map((item) => (
                  <ElementTile
                    key={item.id}
                    item={item}
                    mode="manage"
                    onEdit={() => setEditing({ item })}
                    onDelete={() => setDeleting(item)}
                    onDuplicate={() => void duplicate(item)}
                    canDuplicate={!atLimit}
                  />
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      <ElementForm
        open={editing !== null}
        onOpenChange={(open) => { if (!open) setEditing(null); }}
        item={editing?.item ?? null}
        start={editing && !editing.item ? editing.start : undefined}
        skills={onSkills}
        takenSlugs={takenSlugs}
        elements={items}
        onSubmit={save}
        onCloseAutoFocus={keepFocus}
        onDelete={editing?.item ? () => setDeleting(editing.item) : undefined}
      />

      <ElementDeleteDialog
        item={deleting}
        skills={skills}
        onClose={() => setDeleting(null)}
        onCloseAutoFocus={keepFocus}
        onDelete={async (item) => {
          await remove(item.id);
          // Deleted from its editor: the editor closes with it.
          if (editing?.item?.id === item.id) setEditing(null);
        }}
      />
    </SettingsSection>
  );
}
