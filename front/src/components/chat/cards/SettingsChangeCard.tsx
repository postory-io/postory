"use client";

import Link from "next/link";
import { useEffect } from "react";
import { ArrowUpRight, Check, Undo2 } from "lucide-react";
import { useIntl } from "react-intl";

import { announceElementsChanged } from "@/hooks/useElements";
import { announceSkillsChanged } from "@/hooks/useSkills";
import { cn } from "@/lib/utils";
import type { ActionCard, SettingChange } from "@/types/session";

/** An account page's own fields: its bio, writing profile and posting language. */
const PAGE_SECTIONS = new Set(["bio", "writing_profile", "posting_language"]);

/** Where a change is edited by hand: the skills or Elements page, the AI instructions, or the account's page. */
export function settingsHref(setting: SettingChange): string {
  if (setting.what === "skill") return "/settings/skills";
  if (setting.what === "element") return "/settings/elements";
  if (setting.what === "media") return setting.mediaOp === "settings" ? "/media-library?settings=1" : "/media-library";
  const onAccount = setting.what === "voice" || setting.what === "posting_times"
    || setting.section === "account" || PAGE_SECTIONS.has(setting.section ?? "");
  if (onAccount && setting.connectionId) {
    return `/accounts/${setting.connectionId}`;
  }
  return "/settings/ai-instructions";
}

export interface SettingsChangeCardProps {
  card: ActionCard;
  disabled?: boolean;
  /** Undo (the server restores what it was); none = read-only. */
  onUndo?: (card: ActionCard) => void;
}

/**
 * What a typed ask changed in the user's settings, under the reply: one
 * receipt title ("AI instructions for posts saved"), what it saved, then Undo and Open in
 * Settings. Undone, the title reads muted with no Undo.
 */
export function SettingsChangeCard({ card, disabled, onUndo }: SettingsChangeCardProps) {
  const { formatMessage } = useIntl();
  const setting = card.setting;
  const skillCard = setting?.what === "skill";
  const elementCard = setting?.what === "element";
  const undone = setting?.undone === true;
  // A skill or element saved, changed, deleted or undone here is in every `/` or `@` menu now, no reload.
  useEffect(() => {
    if (skillCard) announceSkillsChanged();
    if (elementCard) announceElementsChanged();
  }, [skillCard, elementCard, undone]);
  if (!setting) return null;
  const skill = setting.skillAfter ?? setting.skillBefore;
  const element = setting.elementAfter ?? setting.elementBefore;

  // What a skill's change did to its cover, and whether it changed nothing else.
  const cover = setting.what === "skill" && setting.skillAfter && (setting.skillBefore?.coverAssetId ?? null) !== setting.skillAfter.coverAssetId
    ? (setting.skillAfter.coverAssetId ? "set" : "removed") : null;
  const coverOnly = cover !== null && !!setting.skillBefore
    && (["slug", "name", "description", "instructions", "kind", "autoApply", "always", "enabled"] as const).every((k) => setting.skillBefore?.[k] === setting.skillAfter?.[k]);

  const title = (() => {
    if (setting.what === "skill") {
      const name = skill?.name ?? "";
      if (!setting.skillBefore) return formatMessage({ id: "studio.setting_card.skill_saved", defaultMessage: "Skill saved · {name}" }, { name });
      if (!setting.skillAfter) return formatMessage({ id: "studio.setting_card.skill_deleted", defaultMessage: "Skill deleted · {name}" }, { name });
      if (coverOnly) {
        return cover === "set"
          ? formatMessage({ id: "studio.setting_card.skill_cover_set", defaultMessage: "Skill cover updated · {name}" }, { name })
          : formatMessage({ id: "studio.setting_card.skill_cover_removed", defaultMessage: "Skill cover removed · {name}" }, { name });
      }
      return formatMessage({ id: "studio.setting_card.skill_updated", defaultMessage: "Skill updated · {name}" }, { name });
    }
    if (setting.what === "element") {
      const name = element?.name ?? "";
      if (!setting.elementBefore) return formatMessage({ id: "studio.setting_card.element_saved", defaultMessage: "Saved to your elements · {name}" }, { name });
      if (!setting.elementAfter) return formatMessage({ id: "studio.setting_card.element_deleted", defaultMessage: "Deleted from your elements · {name}" }, { name });
      return formatMessage({ id: "studio.setting_card.element_updated", defaultMessage: "Element updated · {name}" }, { name });
    }
    if (setting.what === "voice") {
      return setting.afterOn
        ? formatMessage({ id: "studio.setting_card.voice_on", defaultMessage: "Writing in your style on · {account}" }, { account: setting.account ?? "" })
        : formatMessage({ id: "studio.setting_card.voice_off", defaultMessage: "Writing in your style off · {account}" }, { account: setting.account ?? "" });
    }
    if (setting.what === "media") {
      const name = setting.name ?? "";
      switch (setting.mediaOp) {
        case "folder_made": return formatMessage({ id: "studio.setting_card.folder_made", defaultMessage: "Folder created · {name}" }, { name });
        case "folder_renamed": return formatMessage({ id: "studio.setting_card.folder_renamed", defaultMessage: "Folder renamed · {name}" }, { name });
        case "folder_deleted": return formatMessage({ id: "studio.setting_card.folder_deleted", defaultMessage: "Folder deleted · {name}" }, { name });
        case "photos_saved": return formatMessage({ id: "studio.setting_card.photos_saved", defaultMessage: "Saved to media library · {name}" }, { name });
        case "settings": return formatMessage({ id: "studio.setting_card.media_settings", defaultMessage: "Media settings updated" });
        default: return formatMessage({ id: "studio.setting_card.library_files", defaultMessage: "Library updated · {name}" }, { name });
      }
    }
    const account = setting.account ?? "";
    if (setting.what === "posting_times") {
      return formatMessage({ id: "studio.setting_card.posting_times", defaultMessage: "Posting times updated · {account}" }, { account });
    }
    if (setting.section === "bio") {
      return formatMessage({ id: "studio.setting_card.bio", defaultMessage: "Bio updated · {account}" }, { account });
    }
    if (setting.section === "writing_profile") {
      return formatMessage({ id: "studio.setting_card.writing_profile", defaultMessage: "Writing profile updated · {account}" }, { account });
    }
    if (setting.section === "posting_language") {
      return formatMessage({ id: "studio.setting_card.posting_language", defaultMessage: "Posting language updated · {account}" }, { account });
    }
    // The heading names the change as the reply does: a section emptied, lines only taken
    // out, lines only added (saved), or an earlier line changed (as manage_finalize's line).
    const lines = (text?: string | null) => (text ?? "").split("\n").map((l) => l.trim()).filter(Boolean);
    const before = lines(setting.beforeText);
    const after = lines(setting.afterText);
    const change = after.length === 0 ? "cleared"
      : after.length < before.length && after.every((l) => before.includes(l)) ? "removed"
      : before.every((l) => after.includes(l)) ? "saved" : "updated";
    const section = setting.section === "assistant" ? "chat" : setting.section === "account" ? "account" : "post";
    const titles = {
      chat: {
        saved: formatMessage({ id: "studio.setting_card.chat_instructions", defaultMessage: "Assistant Instructions saved" }),
        updated: formatMessage({ id: "studio.setting_card.chat_instructions_updated", defaultMessage: "Assistant Instructions updated" }),
        removed: formatMessage({ id: "studio.setting_card.chat_instructions_removed", defaultMessage: "Removed from Assistant Instructions" }),
        cleared: formatMessage({ id: "studio.setting_card.chat_instructions_cleared", defaultMessage: "Assistant Instructions cleared" }),
      },
      account: {
        saved: formatMessage({ id: "studio.setting_card.account_instructions", defaultMessage: "AI instructions saved · {account}" }, { account }),
        updated: formatMessage({ id: "studio.setting_card.account_instructions_updated", defaultMessage: "AI instructions updated · {account}" }, { account }),
        removed: formatMessage({ id: "studio.setting_card.account_instructions_removed", defaultMessage: "Removed from AI instructions · {account}" }, { account }),
        cleared: formatMessage({ id: "studio.setting_card.account_instructions_cleared", defaultMessage: "AI instructions cleared · {account}" }, { account }),
      },
      post: {
        saved: formatMessage({ id: "studio.setting_card.post_instructions", defaultMessage: "AI instructions for posts saved" }),
        updated: formatMessage({ id: "studio.setting_card.post_instructions_updated", defaultMessage: "AI instructions for posts updated" }),
        removed: formatMessage({ id: "studio.setting_card.post_instructions_removed", defaultMessage: "Removed from AI instructions for posts" }),
        cleared: formatMessage({ id: "studio.setting_card.post_instructions_cleared", defaultMessage: "AI instructions for posts cleared" }),
      },
    };
    return titles[section][change];
  })();

  const rows: { label: string; text: string; muted?: boolean }[] = [];
  if (setting.what === "instructions" || setting.what === "posting_times" || setting.what === "media") {
    if (setting.beforeText?.trim()) {
      rows.push({ label: formatMessage({ id: "studio.setting_card.before", defaultMessage: "Before" }), text: setting.beforeText, muted: true });
    }
    rows.push({
      label: formatMessage({ id: "studio.setting_card.now", defaultMessage: "Now" }),
      text: setting.afterText?.trim() || formatMessage({ id: "studio.setting_card.empty", defaultMessage: "(empty)" }),
    });
  } else if (setting.what === "skill" && skill) {
    if (setting.skillAfter && !coverOnly) {
      rows.push({ label: `/${skill.slug}`, text: skill.description, muted: true });
      rows.push({ label: formatMessage({ id: "studio.setting_card.instructions", defaultMessage: "Instructions" }), text: skill.instructions });
      // On/off and Always, when this change turned them; null on a card from before.
      const before = setting.skillBefore;
      const after = setting.skillAfter;
      const turned = before && after.enabled != null && before.enabled != null && before.enabled !== after.enabled;
      const always = before && after.always != null && before.always != null && before.always !== after.always;
      const auto = before && after.autoApply != null && before.autoApply != null && before.autoApply !== after.autoApply;
      if (turned || auto || always) {
        const parts = [
          turned && (after.enabled
            ? formatMessage({ id: "studio.setting_card.skill_on", defaultMessage: "Turned on" })
            : formatMessage({ id: "studio.setting_card.skill_off", defaultMessage: "Turned off" })),
          auto && (after.autoApply
            ? formatMessage({ id: "studio.setting_card.skill_auto_on", defaultMessage: "Used automatically" })
            : formatMessage({ id: "studio.setting_card.skill_auto_off", defaultMessage: "Only when called with /" })),
          always && (after.always
            ? formatMessage({ id: "studio.setting_card.skill_always_on", defaultMessage: "Always applies to its type of work" })
            : formatMessage({ id: "studio.setting_card.skill_always_off", defaultMessage: "Applies when a request matches" })),
        ].filter(Boolean);
        rows.unshift({ label: formatMessage({ id: "studio.setting_card.skill_state", defaultMessage: "Now" }), text: parts.join(" · ") });
      }
      if (cover) {
        rows.push({
          label: formatMessage({ id: "studio.setting_card.cover", defaultMessage: "Cover" }),
          text: cover === "set"
            ? formatMessage({ id: "studio.setting_card.cover_set", defaultMessage: "New picture" })
            : formatMessage({ id: "studio.setting_card.cover_removed", defaultMessage: "Removed" }),
          muted: true,
        });
      }
    }
  } else if (setting.elementAfter) {
    const { slug, text, assetIds, category } = setting.elementAfter;
    // A voice keeps one audio sample, not images.
    const voice = category === "voice";
    const images = assetIds.length > 0 && (voice
      ? formatMessage({ id: "studio.setting_card.element_voice_sample", defaultMessage: "1 voice sample" })
      : formatMessage(
        { id: "studio.setting_card.element_image_count", defaultMessage: "{count, plural, one {# image} other {# images}}" },
        { count: assetIds.length },
      ));
    if (text.trim()) rows.push({ label: `@${slug}`, text });
    if (images) {
      const label = voice
        ? formatMessage({ id: "studio.setting_card.element_voice", defaultMessage: "Voice" })
        : formatMessage({ id: "studio.setting_card.element_images", defaultMessage: "Images" });
      rows.push({ label: text.trim() ? label : `@${slug}`, text: images, muted: true });
    }
  }

  return (
    <div data-testid="action-settings-change" className="flex w-full max-w-[88%] flex-col gap-1.5 py-1">
      <p className="flex min-w-0 items-center gap-2 text-sm">
        {setting.undone
          ? <Undo2 className="size-3.5 shrink-0 text-faint" aria-hidden />
          : <Check className="size-3.5 shrink-0 text-spot-text" aria-hidden />}
        <span className={cn("min-w-0 truncate", setting.undone ? "text-faint line-through" : "text-ink")}>{title}</span>
      </p>
      {!setting.undone && rows.map((row) => (
        <div key={row.label} className="flex min-w-0 gap-2 pl-[22px] text-[13px] leading-snug">
          <span className="w-20 shrink-0 truncate text-faint">{row.label}</span>
          <span className={cn("line-clamp-4 min-w-0 whitespace-pre-wrap break-words", row.muted ? "text-dim" : "text-ink")}>
            {row.text}
          </span>
        </div>
      ))}
      <span className="flex flex-wrap items-center gap-x-4 gap-y-1 pl-[22px]">
        {setting.undone ? (
          <span className="text-xs text-faint">
            {formatMessage({ id: "studio.setting_card.undone", defaultMessage: "Undone" })}
          </span>
        ) : onUndo && card.offerId && setting.undoable !== false && (
          <button
            type="button"
            disabled={disabled}
            onClick={() => onUndo(card)}
            className="tap-target text-xs text-spot-text hover:underline disabled:opacity-50"
          >
            {formatMessage({ id: "studio.setting_card.undo", defaultMessage: "Undo" })}
          </button>
        )}
        <Link
          href={settingsHref(setting)}
          className="tap-target group/settings flex items-center gap-1 text-xs text-dim hover:text-ink"
        >
          {setting.what === "media"
            ? formatMessage({ id: "studio.setting_card.open_media", defaultMessage: "Open Media" })
            : formatMessage({ id: "studio.setting_card.open", defaultMessage: "Open in Settings" })}
          <ArrowUpRight className="size-3 text-faint transition-colors group-hover/settings:text-spot-text" aria-hidden />
        </Link>
      </span>
    </div>
  );
}
