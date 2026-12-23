"use client";

import { useState } from "react";
import { Layers, Loader2, MoreHorizontal, Pencil, PenLine, Plus, Trash2 } from "lucide-react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { useCreatePostModal } from "@/components/post/useCreatePostModal";
import { SettingsSection } from "@/components/settings/SettingsSection";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty-state";
import { apiErrorText } from "@/lib/apiErrorText";
import { useNetworks } from "@/contexts/NetworksContext";
import { atHandle, platformName } from "@/lib/platformNames";
import { cn } from "@/lib/utils";
import { draftFromPostSet, type PostSet } from "@/services/postSets";

import { toastDraftFromSet } from "./ComposerSets";
import { SetAccountAvatar } from "./SetAccountStack";
import { SetNameDialog } from "./SetNameDialog";
import { usePostSets } from "./usePostSets";

/**
 * Settings → Sets: the user's saved accounts and setup. "Create set" makes one here in the
 * composer (`setMode`; a post's own "Save as set" makes one too); a Set starts a post, is renamed or deleted.
 */
export function SetsSettings() {
  const intl = useIntl();
  const { sets, loaded, failed, rename, remove, refresh } = usePostSets();
  const composer = useCreatePostModal(undefined, "other", true);
  const [starting, setStarting] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<PostSet | null>(null);
  const [deleting, setDeleting] = useState<PostSet | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);

  const start = async (set: PostSet) => {
    if (starting) return;
    setStarting(set.id);
    try {
      const made = await draftFromPostSet(set.id);
      toastDraftFromSet(intl, set, made.droppedAccounts, made.skipped);
      await composer.openEditPost(made.post.id).catch(() => undefined);
    } catch (err) {
      toast.error(intl.formatMessage({ id: "sets.draft.failed", defaultMessage: "Couldn’t start a post from this set" }), {
        description: apiErrorText(err, intl),
      });
    } finally {
      setStarting(null);
    }
  };

  const confirmDelete = async () => {
    if (!deleting) return;
    setIsDeleting(true);
    try {
      await remove(deleting.id);
      setDeleting(null);
      toast.success(intl.formatMessage({ id: "sets.toast.deleted", defaultMessage: "Set deleted" }));
    } catch (err) {
      toast.error(intl.formatMessage({ id: "sets.toast.delete_failed", defaultMessage: "Couldn’t delete the set. Try again." }), {
        description: apiErrorText(err, intl),
      });
    } finally {
      setIsDeleting(false);
    }
  };

  const newSetButton = (
    <Button onClick={() => void composer.openCreatePost().catch(() => undefined)} disabled={composer.isPreparingPost} data-new-set="" data-testid="sets-new">
      {composer.isPreparingPost ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />}
      {intl.formatMessage({ id: "sets.create.button", defaultMessage: "Create set" })}
    </Button>
  );

  let body;
  if (!loaded && !failed) {
    body = (
      <div className="flex items-center justify-center py-12">
        <Loader2 className="size-6 animate-spin text-muted-foreground" />
      </div>
    );
  } else if (!loaded) {
    body = (
      <EmptyState
        icon={Layers}
        title={intl.formatMessage({ id: "sets.load_failed", defaultMessage: "Couldn’t load your sets" })}
        action={
          <Button variant="outline" onClick={() => void refresh()}>
            {intl.formatMessage({ id: "common.retry", defaultMessage: "Retry" })}
          </Button>
        }
      />
    );
  } else if (sets.length === 0) {
    body = (
      <EmptyState
        icon={Layers}
        title={intl.formatMessage({ id: "sets.empty_title", defaultMessage: "No sets yet" })}
        description={intl.formatMessage({
          id: "sets.empty_description",
          defaultMessage: "Pick your channels and settings once, then start posts from them.",
        })}
        action={newSetButton}
        data-testid="sets-empty"
      />
    );
  } else {
    body = (
      <div className="@container">
        <div className="grid grid-cols-1 items-stretch gap-4 @xl:grid-cols-2 @4xl:grid-cols-3" data-testid="sets-grid">
          {sets.map((set) => (
            <SetCard
              key={set.id}
              set={set}
              starting={starting === set.id}
              disabled={!!starting}
              onStart={() => void start(set)}
              onRename={() => setRenaming(set)}
              onDelete={() => setDeleting(set)}
            />
          ))}
        </div>
      </div>
    );
  }

  return (
    <SettingsSection
      title={intl.formatMessage({ id: "settings.tabs.sets", defaultMessage: "Sets" })}
      description={intl.formatMessage({
        id: "sets.page.description",
        defaultMessage: "Accounts and settings you post with often, saved under a name. Start a new post from one in a click.",
      })}
      actions={sets.length > 0 ? newSetButton : undefined}
    >
      {body}

      {renaming && (
        <SetNameDialog
          open
          onOpenChange={(open) => { if (!open) setRenaming(null); }}
          mode="rename"
          initialName={renaming.name}
          onSubmit={async (name) => {
            await rename(renaming.id, name);
            toast.success(intl.formatMessage({ id: "sets.toast.renamed", defaultMessage: "Set renamed" }));
          }}
        />
      )}

      <AlertDialog open={!!deleting} onOpenChange={(open) => { if (!open && !isDeleting) setDeleting(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage({ id: "sets.delete.title", defaultMessage: "Delete set?" })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage(
                { id: "sets.delete.description", defaultMessage: "“{name}” will be deleted. Posts made from it stay." },
                { name: deleting?.name ?? "" },
              )}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isDeleting}>
              {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
            </AlertDialogCancel>
            <Button variant="destructive" onClick={() => void confirmDelete()} disabled={isDeleting} data-testid="set-confirm-delete">
              {isDeleting && <Loader2 className="size-4 animate-spin" />}
              {intl.formatMessage({ id: "common.delete", defaultMessage: "Delete" })}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {composer.createPostModal}
    </SettingsSection>
  );
}

interface SetCardProps {
  set: PostSet;
  starting: boolean;
  disabled: boolean;
  onStart: () => void;
  onRename: () => void;
  onDelete: () => void;
}

/** One Set: its name, its accounts (a disconnected one dimmed and named so), what else it carries. */
function SetCard({ set, starting, disabled, onStart, onRename, onDelete }: SetCardProps) {
  const intl = useIntl();
  useNetworks(); // a name's "@" is the network's, once the catalog has loaded
  const carries: string[] = [];
  const text = set.parts.find((p) => p.trim());
  if (set.first_comment) carries.push(intl.formatMessage({ id: "sets.card.first_comment", defaultMessage: "First comment" }));
  if (set.labels.length) {
    carries.push(intl.formatMessage(
      { id: "sets.card.labels", defaultMessage: "{count, plural, one {# tag} other {# tags}}" },
      { count: set.labels.length },
    ));
  }
  if (set.plug) carries.push(intl.formatMessage({ id: "sets.card.plug", defaultMessage: "Auto-plug" }));
  const allGone = set.accounts.every((a) => !a.connected);

  return (
    <div className="flex flex-col gap-3 rounded-xl border bg-card p-4" data-testid="set-card">
      <div className="flex items-start justify-between gap-2">
        <h3 className="min-w-0 truncate text-sm font-semibold">{set.name}</h3>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              className="-mr-2 -mt-1 size-8 shrink-0"
              aria-label={intl.formatMessage({ id: "sets.card.more", defaultMessage: "More for this set" })}
            >
              <MoreHorizontal className="size-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={onRename}>
              <Pencil className="size-4" />
              {intl.formatMessage({ id: "sets.card.rename", defaultMessage: "Rename" })}
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={onDelete} className="text-destructive focus:text-destructive">
              <Trash2 className="size-4" />
              {intl.formatMessage({ id: "common.delete", defaultMessage: "Delete" })}
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      <ul className="flex flex-wrap gap-x-4 gap-y-2">
        {set.accounts.map((a) => (
          <li key={a.connection_id} className="flex min-w-0 max-w-full items-center gap-2 text-sm">
            <SetAccountAvatar account={a} size={24} />
            <span className={cn("ltr-run truncate", !a.connected && "text-muted-foreground")}>
              {atHandle(a.handle, a.platform, a.display_name)}
              {a.connected && <span className="sr-only">{` ${platformName(a.platform)}`}</span>}
            </span>
            {!a.connected && (
              <span className="shrink-0 text-xs text-muted-foreground">
                {intl.formatMessage({ id: "sets.card.disconnected", defaultMessage: "disconnected" })}
              </span>
            )}
          </li>
        ))}
      </ul>

      {text && <p className="line-clamp-2 text-xs text-muted-foreground">{text}</p>}
      {carries.length > 0 && <p className="text-xs text-muted-foreground">{carries.join(" · ")}</p>}

      {allGone && (
        <p className="text-xs text-wait-text">
          {intl.formatMessage({ id: "sets.card.all_gone", defaultMessage: "None of its accounts is connected any more." })}
        </p>
      )}
      <div className="mt-auto pt-1">
        <Button variant="outline" size="sm" onClick={onStart} disabled={disabled || allGone} data-testid="set-start">
          {starting ? <Loader2 className="size-4 animate-spin" /> : <PenLine className="size-4" />}
          {intl.formatMessage({ id: "sets.card.start", defaultMessage: "Write a post from it" })}
        </Button>
      </div>
    </div>
  );
}
