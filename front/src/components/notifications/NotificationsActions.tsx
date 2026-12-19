"use client";

import { useState } from "react";
import { CheckCheck, MoreHorizontal, Trash2 } from "lucide-react";
import { FormattedMessage, useIntl } from "react-intl";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

interface NotificationsActionsProps {
  unreadCount: number;
  selectedCount: number;
  allSelected: boolean;
  onToggleAll: () => void;
  onMarkAllRead: () => void;
  onDeleteSelected: () => void;
  onDeleteAll: () => void;
}

/**
 * The notifications page's header actions: the "{n} selected" count
 * while a selection exists, "Mark all as read", then an overflow menu with select all / clear, Delete selected and Delete all. The
 * page renders it only while it has notifications. "Delete all" asks first, in
 * a dialog opened from the menu item (controlled: a menu item cannot be a
 * dialog trigger once the menu closes). On a phone the mark-all button is its
 * icon, named by `aria-label`, so the title row keeps its room.
 */
export function NotificationsActions({
  unreadCount,
  selectedCount,
  allSelected,
  onToggleAll,
  onMarkAllRead,
  onDeleteSelected,
  onDeleteAll,
}: NotificationsActionsProps) {
  const intl = useIntl();
  const [confirmOpen, setConfirmOpen] = useState(false);
  const markAllLabel = intl.formatMessage({ id: "notifications.markAllRead", defaultMessage: "Mark all as read" });

  return (
    <>
      {/* The selection's only feedback besides the checkboxes, so it stays
          outside the menu where it can be seen. */}
      {selectedCount > 0 && (
        <span className="whitespace-nowrap text-sm text-muted-foreground" aria-live="polite">
          <FormattedMessage
            id="notifications.selectedCount"
            defaultMessage="{count} selected"
            values={{ count: selectedCount }}
          />
        </span>
      )}
      <Button variant="ghost" size="sm" onClick={onMarkAllRead} disabled={unreadCount === 0} aria-label={markAllLabel}>
        <CheckCheck className="size-4" />
        <span className="hidden sm:inline">{markAllLabel}</span>
      </Button>
      {/* Non-modal: a modal menu and the dialog it opens both lock
          `pointer-events` on <body>, and the menu's cleanup can run after the
          dialog's and leave the page unclickable once the dialog closes. */}
      <DropdownMenu modal={false}>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="icon-sm"
            data-testid="notifications-more"
            aria-label={intl.formatMessage({ id: "notifications.more_actions", defaultMessage: "More actions" })}
          >
            <MoreHorizontal className="size-4" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="min-w-44">
          <DropdownMenuItem onSelect={onToggleAll}>
            {allSelected ? (
              <FormattedMessage id="notifications.clear_selection" defaultMessage="Clear selection" />
            ) : (
              <FormattedMessage id="notifications.selectAll" defaultMessage="Select all" />
            )}
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={onDeleteSelected} disabled={selectedCount === 0}>
            <FormattedMessage id="notifications.deleteSelected" defaultMessage="Delete selected" />
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            variant="destructive"
            data-testid="notifications-delete-all"
            onSelect={() => setConfirmOpen(true)}
          >
            <Trash2 className="size-4" />
            <FormattedMessage id="notifications.deleteAll" defaultMessage="Delete all" />
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <AlertDialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              <FormattedMessage id="notifications.deleteAll" defaultMessage="Delete all" />
            </AlertDialogTitle>
            <AlertDialogDescription>
              <FormattedMessage
                id="notifications.confirmDeleteAll"
                defaultMessage="This will remove every notification, including unread ones. This action can't be undone."
              />
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>
              <FormattedMessage id="common.cancel" defaultMessage="Cancel" />
            </AlertDialogCancel>
            <AlertDialogAction onClick={onDeleteAll}>
              <FormattedMessage id="common.delete" defaultMessage="Delete" />
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
