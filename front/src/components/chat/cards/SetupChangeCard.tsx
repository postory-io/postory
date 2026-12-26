"use client";

import { ArrowUpRight, Check, Undo2 } from "lucide-react";
import { useIntl } from "react-intl";

import { settingFieldLabel, settingFields } from "@/components/post/networkSettingsSchema";
import { dataPlatformName } from "@/lib/accountDataPlatforms";
import { settingsSchema } from "@/lib/networkLimits";
import { formatSlotTime } from "@/components/studio/workspace/placementText";
import { accountHandle, type StudioAccountRef } from "@/components/studio/workspace/types";
import type { ActionCard, SetupChangeRow } from "@/types/session";

export interface SetupChangeCardProps {
  card: ActionCard;
  accounts: StudioAccountRef[];
  /** The board's posts in order: the card names its post by number. */
  postIds?: readonly string[];
  disabled?: boolean;
  /** Undo: exactly this card's change (its `offerId`); none = read-only (a past reply, a read-only view). */
  onUndo?: (card: ActionCard) => void;
  /** Show on card: the work panel opens on the post, at the changed account. */
  onShow?: (card: ActionCard) => void;
}

/**
 * What a turn changed in a board post's accounts, text versions or network settings,
 * under the reply, in the settings receipt's shape (`SettingsChangeCard`): one title, one row per
 * account and change, then Undo (that change only, by the card's id) and Show on card.
 */
export function SetupChangeCard({ card, accounts, postIds, disabled, onUndo, onShow }: SetupChangeCardProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const rows = card.setupChanges ?? [];
  if (!rows.length) return null;
  const n = card.sessionPostId && postIds ? postIds.indexOf(card.sessionPostId) + 1 : 0;
  const title = n > 0
    ? formatMessage({ id: "studio.setup_card.title", defaultMessage: "Post {n} updated" }, { n })
    : formatMessage({ id: "studio.setup_card.title_any", defaultMessage: "Post updated" });

  const label = (id: string) => {
    const account = accounts.find((a) => a.id === id);
    if (!account) return formatMessage({ id: "studio.setup_card.an_account", defaultMessage: "An account" });
    const handle = accountHandle(account);
    return [dataPlatformName(account.platform), handle].filter(Boolean).join(" ");
  };
  const settingNames = (row: SetupChangeRow) => {
    const platform = accounts.find((a) => a.id === row.connectionId)?.platform ?? "";
    const fields = platform ? settingFields(platform, settingsSchema(platform) as Record<string, unknown> | null) : [];
    return intl.formatList(row.keys.map((key) => {
      const field = fields.find((f) => f.name === key);
      return field ? settingFieldLabel(intl, platform, field) : key.replace(/_/g, " ");
    }), { type: "conjunction" });
  };
  const text = (row: SetupChangeRow) => {
    switch (row.change) {
      case "added":
        return formatMessage({ id: "studio.setup_card.added", defaultMessage: "Added" });
      case "removed":
        return row.cancelledAt
          ? formatMessage(
            { id: "studio.setup_card.removed_cancelled", defaultMessage: "Taken off · its {time} delivery cancelled" },
            { time: formatSlotTime(row.cancelledAt, intl) },
          )
          : formatMessage({ id: "studio.setup_card.removed", defaultMessage: "Taken off" });
      case "own_text":
        return formatMessage({ id: "studio.setup_card.own_text", defaultMessage: "Own text" });
      case "shared_text":
        return formatMessage({ id: "studio.setup_card.shared_text", defaultMessage: "Shared text again" });
      default:
        return formatMessage({ id: "studio.setup_card.settings", defaultMessage: "Settings: {names}" }, { names: settingNames(row) });
    }
  };

  return (
    <div data-testid="action-setup-change" className="flex w-full max-w-[88%] flex-col gap-1.5 py-1">
      <p className="flex min-w-0 items-center gap-2 text-sm">
        {card.undone
          ? <Undo2 className="size-3.5 shrink-0 text-faint" aria-hidden />
          : <Check className="size-3.5 shrink-0 text-spot-text" aria-hidden />}
        <span className={card.undone ? "min-w-0 truncate text-faint line-through" : "min-w-0 truncate text-ink"}>{title}</span>
      </p>
      {!card.undone && rows.map((row, index) => (
        <div key={`${row.connectionId}-${row.change}-${index}`} className="flex min-w-0 gap-2 pl-[22px] text-[13px] leading-snug">
          <span className="w-40 shrink-0 truncate text-faint">{label(row.connectionId)}</span>
          <span className="min-w-0 break-words text-ink" suppressHydrationWarning>{text(row)}</span>
        </div>
      ))}
      {card.undone && card.undoNote && (
        <p className="pl-[22px] text-[13px] leading-snug text-dim">{card.undoNote}</p>
      )}
      <span className="flex flex-wrap items-center gap-x-4 gap-y-1 pl-[22px]">
        {card.undone ? (
          <span className="text-xs text-faint">
            {formatMessage({ id: "studio.setup_card.undone", defaultMessage: "Undone" })}
          </span>
        ) : onUndo && card.offerId && (
          <button
            type="button"
            disabled={disabled}
            onClick={() => onUndo(card)}
            className="tap-target text-xs text-spot-text hover:underline disabled:opacity-50"
          >
            {formatMessage({ id: "studio.setup_card.undo", defaultMessage: "Undo" })}
          </button>
        )}
        {onShow && card.cardFocus && (
          <button
            type="button"
            onClick={() => onShow(card)}
            className="tap-target group/show flex items-center gap-1 text-xs text-dim hover:text-ink"
          >
            {formatMessage({ id: "studio.setup_card.show", defaultMessage: "Show on card" })}
            <ArrowUpRight className="size-3 text-faint transition-colors group-hover/show:text-spot-text" aria-hidden />
          </button>
        )}
      </span>
    </div>
  );
}
