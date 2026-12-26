"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { usePathname } from "@/lib/i18n/usePathname";
import { Globe, Loader2, MoreHorizontal, Pencil, Share2, Trash2 } from "lucide-react";
import { FormattedMessage, useIntl } from "react-intl";

import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { ShareChatDialog } from "@/components/share/ShareChatDialog";
import { useChatShare } from "@/hooks/useChatShare";
import { useProcessingSession } from "@/contexts/ProcessingSessionContext";
import type { useStudioProjects } from "@/hooks/useStudioProjects";
import { Hint } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { refusalText } from "@/lib/apiErrorText";
import { ApiError } from "@/services/api";
import type { StudioProjectSummary } from "@/types/studio";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { formatTimeAgo } from "@/components/ui/time-ago";
import { START_PATH } from "./agentRoutes";
import { projectHref } from "./railConfig";

/**
 * A rename or delete that has not answered by now is aborted and said to have failed,
 * with a retry: its dialog is never left pending. An aborted delete may
 * still have gone through on the server; the retry then finds it gone (404), which is deleted.
 */
export const RAIL_WRITE_TIMEOUT_MS = 20_000;

/** A chat holds up to five accounts; its row shows three, then "+N", so the age always fits. */
const SHOWN_ACCOUNTS = 3;

async function withTimeout<T>(run: (signal: AbortSignal) => Promise<T>): Promise<T> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  // The timeout rejects on its own: apiRequest answers an aborted fetch with a promise
  // that never settles, so the abort alone would leave the dialog pending forever.
  const timedOut = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      controller.abort();
      reject(new Error("The request timed out"));
    }, RAIL_WRITE_TIMEOUT_MS);
  });
  try {
    return await Promise.race([run(controller.signal), timedOut]);
  } finally {
    clearTimeout(timer);
  }
}

interface ProjectRowProps {
  project: StudioProjectSummary;
  state: ReturnType<typeof useStudioProjects>;
  onNavigate: () => void;
  /** Its menu or a dialog opened (true) or closed (false): they portal outside the panel, which holds its peek open meanwhile. */
  onLayerOpenChange?: (open: boolean) => void;
}

/** One project in the chat panel: its link, its accounts and age, and the rename / delete menu. */
export function ProjectRow({ project, state, onNavigate, onLayerOpenChange }: ProjectRowProps) {
  const pathname = usePathname();
  const router = useRouter();
  const intl = useIntl();
  const { processingSessionIds } = useProcessingSession();
  const [menuOpen, setMenuOpen] = useState(false);
  const [renameOpen, setRenameOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [shareOpen, setShareOpen] = useState(false);
  const share = useChatShare(project.id, { enabled: shareOpen, surface: "list" });
  const [title, setTitle] = useState(project.title);
  const [busy, setBusy] = useState(false);
  // A failed rename or delete says so inside its dialog, which stays open to retry or cancel.
  // While one is pending its dialog cannot be closed: a request left behind could still land
  // after the user saw the dialog go (a delete that "cancelled" then deleted, W8b).
  const [renameError, setRenameError] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const href = projectHref(project);
  const active = pathname === href;
  // One open/close pair per open stretch, released on unmount too (a deleted row).
  const layerOpen = menuOpen || renameOpen || deleteOpen || shareOpen;
  useEffect(() => {
    if (!layerOpen || !onLayerOpenChange) return;
    onLayerOpenChange(true);
    return () => onLayerOpenChange(false);
  }, [layerOpen, onLayerOpenChange]);
  // An untitled chat comes with an empty title (studio_projects.py): labelled here.
  const shownTitle = project.title || intl.formatMessage({ id: "studio.rail.untitled", defaultMessage: "Untitled chat" });
  const publicLabel = intl.formatMessage({ id: "studio.rail.public", defaultMessage: "Public: anyone with the link can read it" });
  const processing = project.kind === "ai" && (
    project.activityState === "processing" || processingSessionIds.has(project.id)
  );

  const submitRename = async () => {
    if (busy) return;
    const next = title.trim();
    if (!next || next === project.title) return setRenameOpen(false);
    setBusy(true);
    setRenameError(null);
    try {
      await withTimeout((signal) => state.rename(project.kind, project.id, next, signal));
      setRenameOpen(false);
    } catch {
      setRenameError(intl.formatMessage({ id: "studio.rail.rename_error", defaultMessage: "Chat name couldn’t be changed." }));
    } finally {
      setBusy(false);
    }
  };

  const submitDelete = async () => {
    if (busy) return;
    setBusy(true);
    setDeleteError(null);
    try {
      await withTimeout((signal) => state.remove(project.kind, project.id, signal));
      setDeleteOpen(false);
      if (active) router.push(START_PATH);
    } catch (error) {
      const failed = intl.formatMessage({ id: "studio.rail.delete_error", defaultMessage: "Chat couldn’t be deleted." });
      setDeleteError(
        project.kind === "ai" && error instanceof ApiError && error.status === 409
          ? refusalText(error, intl, error.detail, failed)
          : failed,
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={cn("group relative rounded-[10px]", active ? "bg-foreground text-background" : "text-foreground")}>
      <Link
        href={href}
        onClick={onNavigate}
        aria-current={active ? "page" : undefined}
        className={cn(
          "block min-w-0 rounded-[10px] px-2 py-2 pr-8 transition-colors",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
          !active && "hover:bg-foreground/[0.06]",
        )}
      >
        <div className="flex min-w-0 items-center gap-2">
          {processing && <Loader2 className={cn("size-3.5 shrink-0 animate-spin", !active && "text-spot-text")} />}
          <span className="truncate text-sm font-medium">{shownTitle}</span>
        </div>
        <div className={cn("mt-1 flex min-w-0 items-center gap-3.5 text-[11px]", active ? "text-background/60" : "text-faint")}>
          {project.accounts.length > 0 && (
            <span className="flex shrink-0 items-center gap-2" data-testid="chat-row-accounts">
              {project.accounts.slice(0, SHOWN_ACCOUNTS).map((account) => (
                <PlatformAvatar
                  key={account.id}
                  platform={account.platform}
                  avatarUrl={account.avatarUrl}
                  username={account.username}
                  displayName={account.displayName}
                  size={20}
                  deferUntilVisible
                />
              ))}
              {project.accounts.length > SHOWN_ACCOUNTS && (
                <span className="font-mono tabular-nums">+{project.accounts.length - SHOWN_ACCOUNTS}</span>
              )}
            </span>
          )}
          <span className="truncate">{formatTimeAgo(project.updatedAt, intl)}</span>
          {project.isPublic && (
            <Hint content={publicLabel}>
              <span role="img" aria-label={publicLabel} data-testid="chat-row-public" className="ml-auto flex shrink-0">
                <Globe aria-hidden className="size-3.5" />
              </span>
            </Hint>
          )}
        </div>
      </Link>
      <DropdownMenu open={menuOpen} onOpenChange={setMenuOpen}>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label={intl.formatMessage({ id: "studio.rail.row_menu", defaultMessage: "Chat actions for {title}" }, { title: shownTitle })}
            className={cn(
              "absolute right-1 top-1.5 size-7 rounded-[8px] opacity-0 group-hover:opacity-100 focus-visible:opacity-100 data-[state=open]:opacity-100 max-md:opacity-100 [@media(hover:none)]:opacity-100",
              active ? "text-background hover:bg-background/15 hover:text-background" : "hover:bg-foreground/[0.08]",
            )}
          >
            <MoreHorizontal className="size-4" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start">
          <DropdownMenuItem onSelect={() => { setTitle(project.title); setRenameError(null); setRenameOpen(true); }}><Pencil className="size-4" /><FormattedMessage id="studio.rail.rename" defaultMessage="Rename" /></DropdownMenuItem>
          {project.kind === "ai" && (
            <DropdownMenuItem onSelect={() => setShareOpen(true)}><Share2 className="size-4" /><FormattedMessage id="studio.share.button" defaultMessage="Share" /></DropdownMenuItem>
          )}
          <DropdownMenuItem className="text-block-text" onSelect={() => { setDeleteError(null); setDeleteOpen(true); }} disabled={processing}><Trash2 className="size-4" /><FormattedMessage id="common.delete" defaultMessage="Delete" /></DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>

      <ShareChatDialog open={shareOpen} onOpenChange={setShareOpen} share={share} />
      <Dialog open={renameOpen} onOpenChange={(open) => { if (open || !busy) setRenameOpen(open); }}>
        <DialogContent closeDisabled={busy}>
          <DialogHeader><DialogTitle>{intl.formatMessage({ id: "studio.rail.rename_title", defaultMessage: "Rename chat" })}</DialogTitle></DialogHeader>
          <Input value={title} placeholder={!project.title ? shownTitle : undefined} onChange={(event) => setTitle(event.target.value)} maxLength={120} autoFocus enterKeyHint="done" onKeyDown={(event) => { if (event.key === "Enter") void submitRename(); }} />
          {renameError && <p role="alert" className="text-sm text-block-text">{renameError}</p>}
          <DialogFooter><Button variant="outline" onClick={() => setRenameOpen(false)} disabled={busy}><FormattedMessage id="common.cancel" defaultMessage="Cancel" /></Button><Button onClick={() => void submitRename()} disabled={busy || !title.trim()}><FormattedMessage id="studio.rail.save_name" defaultMessage="Save name" /></Button></DialogFooter>
        </DialogContent>
      </Dialog>
      <AlertDialog open={deleteOpen} onOpenChange={(open) => { if (open || !busy) setDeleteOpen(open); }}>
        <AlertDialogContent>
          <AlertDialogHeader><AlertDialogTitle>{intl.formatMessage({ id: "studio.rail.delete_title", defaultMessage: "Delete chat?" })}</AlertDialogTitle><AlertDialogDescription>{intl.formatMessage({ id: "studio.rail.delete_body", defaultMessage: "This permanently deletes “{title}” and its Studio history. Scheduled and published posts stay in Calendar. Scheduled auto-publishing still runs unless you cancel it there; reminders also remain. This cannot be undone." }, { title: shownTitle })}</AlertDialogDescription></AlertDialogHeader>
          {deleteError && <p role="alert" className="text-sm text-block-text">{deleteError}</p>}
          <AlertDialogFooter><AlertDialogCancel disabled={busy}><FormattedMessage id="common.cancel" defaultMessage="Cancel" /></AlertDialogCancel><AlertDialogAction onClick={(event) => { event.preventDefault(); void submitDelete(); }} disabled={busy} variant="danger">{busy ? <FormattedMessage id="studio.rail.deleting" defaultMessage="Deleting…" /> : <FormattedMessage id="common.delete" defaultMessage="Delete" />}</AlertDialogAction></AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
