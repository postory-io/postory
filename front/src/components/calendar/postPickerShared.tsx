"use client";
import * as React from "react";
import { ChevronDown } from "lucide-react";
import type { IntlShape } from "react-intl";
import { cn } from "@/lib/utils";
import type { Post } from "@/types/post";

/**
 * Grouping helpers for the post picker (SelectPostModal — pick a post to
 * schedule): it browses drafts and scheduled posts grouped by status.
 */

export type GroupKey = "scheduled" | "drafts";

export function groupLabel(g: GroupKey, intl: IntlShape): string {
  return g === "scheduled"
    ? intl.formatMessage({ id: "calendar.select_post.group_scheduled", defaultMessage: "Scheduled" })
    : intl.formatMessage({ id: "calendar.select_post.group_drafts", defaultMessage: "Drafts" });
}

export function classifyPost(p: Post): GroupKey {
  if (p.status === "scheduled") return "scheduled";
  return "drafts";
}

export function GroupHeader({
  label,
  count,
  open,
  onToggle,
}: {
  label: string;
  count: number;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onToggle}
      className="w-full flex items-center gap-2 px-1 py-1.5 text-left text-[12px] font-semibold text-foreground hover:text-foreground transition-colors"
    >
      <ChevronDown
        className={cn(
          "size-3.5 transition-transform text-foreground-tertiary",
          open ? "rotate-0" : "-rotate-90",
        )}
      />
      <span>{label}</span>
      <span className="text-[11px] font-normal text-foreground-tertiary">
        {count}
      </span>
    </button>
  );
}
