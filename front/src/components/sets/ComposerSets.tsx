"use client";

import { useState, type ReactNode } from "react";
import { Layers, Loader2 } from "lucide-react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import type { ComposerView } from "@/components/post/composerContext";
import type { SplitAction } from "@/components/post/useComposerSplitActions";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { apiErrorText } from "@/lib/apiErrorText";
import { atHandle, platformName } from "@/lib/platformNames";
import { draftFromPostSet, type DroppedAccount, type PostSet } from "@/services/postSets";
import { cloudLines } from "@/lib/cloudLines";

import { SetAccountStack } from "./SetAccountStack";
import { SetNameDialog } from "./SetNameDialog";
import { usePostSets } from "./usePostSets";

type IntlLike = ReturnType<typeof useIntl>;

/** "@me_x (X)" for each account a Set dropped. */
export function droppedNames(dropped: DroppedAccount[]): string {
  return dropped.map((d) => `${atHandle(d.handle, d.platform)} (${platformName(d.platform)})`).join(", ");
}

/** The toast a draft from a Set gets: made, with what of the Set it could not take. */
export function toastDraftFromSet(intl: IntlLike, set: PostSet, dropped: DroppedAccount[], skipped: string[]) {
  const notes: string[] = [];
  if (dropped.length) {
    notes.push(intl.formatMessage(
      { id: "sets.draft.dropped", defaultMessage: "Left out, no longer connected: {accounts}." },
      { accounts: droppedNames(dropped) },
    ));
  }
  if (skipped.includes("auto_plug")) {
    notes.push(intl.formatMessage({ id: "sets.draft.skipped_plug", defaultMessage: "Auto-plug was left off: your plan or these channels don’t include it." }));
  }
  if (skipped.includes("first_comment")) {
    notes.push(intl.formatMessage({ id: "sets.draft.skipped_comment", defaultMessage: "The first comment was left off: these channels don’t take one." }));
  }
  if (skipped.includes("thread")) {
    notes.push(intl.formatMessage({ id: "sets.draft.skipped_thread", defaultMessage: "The thread is one post now: these channels don’t take threads." }));
  }
  const labelsSkipped = skipped.includes("labels") ? cloudLines.setLabelsSkipped?.(intl.formatMessage) : undefined;
  if (labelsSkipped) notes.push(labelsSkipped);
  toast.success(
    intl.formatMessage({ id: "sets.draft.made", defaultMessage: "New draft from “{name}”" }, { name: set.name }),
    notes.length ? { description: notes.join(" ") } : undefined,
  );
}

/**
 * A new, untouched composer's "Start from a set" (only when the user has Sets and the opener can show another
 * post): the draft is made from the Set and the composer reopens on it, as a duplicate opens.
 */
export function StartFromSet(props: { c: ComposerView; className?: string; ghost?: boolean }) {
  // An edit, or an opener that cannot show the new draft: no picker, and no read of the Sets either.
  if (props.c.isEditMode || !props.c.onOpenPost) return null;
  return <SetPicker {...props} />;
}

function SetPicker({ c, className, ghost = false }: { c: ComposerView; className?: string; ghost?: boolean }) {
  const intl = useIntl();
  const { sets } = usePostSets();
  const [busy, setBusy] = useState(false);
  const touched = c.hasPendingEdits || !!c.newPostContent?.trim() || !!c.draftPostId;
  if (touched || sets.length === 0) return null;

  const start = async (set: PostSet) => {
    if (busy || c.isBusy) return;
    setBusy(true);
    try {
      const made = await draftFromPostSet(set.id);
      toastDraftFromSet(intl, set, made.droppedAccounts, made.skipped);
      c.onOpenChange(false);
      c.onPostCreated(made.post.id);
      c.onOpenPost?.(made.post.id);
    } catch (err) {
      toast.error(intl.formatMessage({ id: "sets.draft.failed", defaultMessage: "Couldn’t start a post from this set" }), {
        description: apiErrorText(err, intl),
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant={ghost ? "ghost" : "outline"} size="sm" disabled={busy || c.isBusy} className={className} data-testid="composer-start-from-set">
          {busy ? <Loader2 className="size-4 animate-spin" aria-hidden="true" /> : <Layers className="size-4" aria-hidden="true" />}
          <span>
            {intl.formatMessage({ id: "sets.start.button", defaultMessage: "Start from a set" })}
          </span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="max-h-80 min-w-56 max-w-80 overflow-y-auto">
        {sets.map((set) => (
          <DropdownMenuItem
            key={set.id}
            onSelect={() => void start(set)}
            disabled={set.accounts.every((a) => !a.connected)}
            className="gap-4"
            data-testid="composer-set-option"
          >
            <span className="min-w-0 flex-1 truncate">{set.name}</span>
            <SetAccountStack accounts={set.accounts} />
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/**
 * The split menu's "Save as set": the post is saved first (the composer's own save, so the Set is what is on
 * screen), then kept as a Set under the name the user gives. Not for a chat card's hidden copy. A composer with
 * channels picked and nothing written yet makes a Set of those accounts and their settings alone.
 * `tagsSettled`: the post's tag writes, which a Set reads off the saved post.
 * Creating a Set (`setMode`) it is "Save set": the draft it was read from is deleted and the composer closes.
 */
export function useSaveAsSet(c: ComposerView, tagsSettled: () => Promise<void>): {
  action: SplitAction | null;
  /** Why it is off: no channel picked, or a part left empty. */
  reason: string | null;
  dialog: ReactNode;
} {
  const intl = useIntl();
  const { save } = usePostSets();
  const [open, setOpen] = useState(false);
  if (c.sessionId || c.addToDraftsMode) return { action: null, reason: null, dialog: null };

  const hasAccount = c.variantConnectionIds.size > 0 || !!c.newPostConnectionId;
  const unwritten = hasAccount && !c.isThread && !c.newPostContent.trim()
    && Object.keys(c.partsOverrides).length === 0 && Object.values(c.contentOverrides).every((text) => !text.trim());
  const ready = c.contentValid || unwritten;

  const ownTexts = [...c.variantConnectionIds].some((id) =>
    id in c.partsOverrides || (!!c.contentOverrides[id]?.trim() && c.contentOverrides[id] !== c.newPostContent));

  const submit = async (name: string, replace: boolean) => {
    if (c.mediaIsUploading || c.mediaHasUploadErrors || !ready) {
      throw new Error(intl.formatMessage({
        id: "sets.save.not_ready",
        defaultMessage: "Finish the post first: its files are still uploading or a part is empty.",
      }));
    }
    c.setIsCreating(true);
    let postId: string;
    try {
      await tagsSettled();
      postId = (await c.writeContentToServer(false)).id;
    } catch (err) {
      c.showSaveError(err, intl.formatMessage({ id: "composer.toast.save_post_failed", defaultMessage: "Failed to save post" }));
      throw err;
    } finally {
      c.setIsCreating(false);
    }
    const set = await save(postId, name, replace);
    toast.success(intl.formatMessage({ id: "sets.save.done", defaultMessage: "Saved as set “{name}”" }, { name: set.name }));
    if (c.setMode) await c.confirmCancelCreate();
  };

  return {
    reason: !hasAccount
      ? intl.formatMessage({ id: "composer.footer.reason_no_channel", defaultMessage: "Choose at least one channel above" })
      : !ready
        ? intl.formatMessage({ id: "sets.create.empty_part", defaultMessage: "Fill in or remove the empty part" })
        : null,
    action: {
      key: "save_set",
      label: c.setMode
        ? intl.formatMessage({ id: "sets.save.submit", defaultMessage: "Save set" })
        : intl.formatMessage({ id: "sets.save.title", defaultMessage: "Save as set" }),
      onSelect: () => setOpen(true),
      disabled: c.isBusy || c.mediaIsUploading || !ready,
    },
    dialog: open ? <SetNameDialog open onOpenChange={setOpen} mode="save" ownTexts={ownTexts} onSubmit={submit} /> : null,
  };
}
