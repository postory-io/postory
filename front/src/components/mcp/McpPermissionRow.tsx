"use client";

import { Lock } from "lucide-react";

import { Checkbox } from "@/components/ui/checkbox";
import { cn } from "@/lib/utils";

/**
 * One permission row: a checkbox, its label and the line under it. Shared by
 * the consent page and the Connected apps card so the two render a permission
 * the same way; which rows exist is `permissions.ts`.
 *
 * `locked` is the always-on row ("Postory drafts"). A plain disabled checkbox
 * keeps the clay accent under a 50% fade, which in dark mode reads exactly like
 * a ticked box the user could still untick. A locked one drops
 * to the muted surface at full opacity and carries a lock beside its label, so
 * the boxes that ARE a choice stay the clay ones — in both themes.
 */
interface McpPermissionRowProps {
  label: string;
  hint: string;
  checked: boolean;
  disabled?: boolean;
  /**
   * The permission is granted whatever this screen sends, so the row is a
   * statement, not a control. Purely presentational: `disabled` is still what
   * stops the box being clicked.
   */
  locked?: boolean;
  onCheckedChange?: (checked: boolean) => void;
  testId?: string;
  /** A second line under the hint — why the row cannot be used, for instance. */
  note?: string;
  /** One line in place of the hint, which then opens on a click (`detailsLabel`): the consent page, where four full hints hid the choice. */
  brief?: string;
  detailsLabel?: string;
}

export function McpPermissionRow({
  label,
  hint,
  checked,
  disabled,
  locked = false,
  onCheckedChange,
  testId,
  note,
  brief,
  detailsLabel,
}: McpPermissionRowProps) {
  return (
    <div className="flex items-start gap-3">
      <Checkbox
        checked={checked}
        disabled={disabled}
        aria-label={label}
        data-testid={testId}
        className={cn(
          locked &&
            // App tokens only — muted surface, input border, muted foreground.
            // The fade and the clay fill both come off, so the tick is legible
            // and unmistakably not a choice. `cn` merges these over the
            // primitive's own checked/disabled rules, last one wins.
            "disabled:opacity-100 disabled:bg-muted data-[state=checked]:border-muted-foreground/40 data-[state=checked]:bg-muted data-[state=checked]:text-muted-foreground"
        )}
        onCheckedChange={(value) => onCheckedChange?.(value === true)}
      />
      <div className="min-w-0">
        <div className="flex items-center gap-1.5 text-sm">
          <span>{label}</span>
          {locked && (
            // The same fact for the eye that the checkbox already announces to
            // a screen reader (checked, disabled). The sentence is in the hint.
            <Lock
              className="size-3 shrink-0 text-muted-foreground"
              aria-hidden="true"
            />
          )}
        </div>
        <div className="text-xs text-muted-foreground">{brief ?? hint}</div>
        {brief && (
          <details className="mt-1 text-xs text-muted-foreground">
            <summary className="w-fit cursor-pointer underline underline-offset-2 pointer-coarse:py-3">{detailsLabel}</summary>
            <p className="mt-1">{hint}</p>
          </details>
        )}
        {note && <div className="mt-0.5 text-xs text-muted-foreground">{note}</div>}
      </div>
    </div>
  );
}
