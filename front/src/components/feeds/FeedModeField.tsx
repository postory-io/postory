"use client";

import { useIntl } from "react-intl";

import { FEED_MODES, modeHint, modeLabel } from "@/components/feeds/feedText";
import type { FeedMode } from "@/services/feeds";

/** What happens to each draft: three radios, each with its one-line hint. */
export function FeedModeField({
  value,
  disabled,
  onChange,
  idPrefix,
  slotsOff = false,
}: {
  value: FeedMode;
  disabled: boolean;
  onChange: (mode: FeedMode) => void;
  idPrefix: string;
  /** A chosen channel has its posting slots off: the slot modes say what it gets instead. */
  slotsOff?: boolean;
}) {
  const intl = useIntl();
  return (
    <fieldset className="flex flex-col gap-2 border-t pt-4 pointer-coarse:gap-0">
      <legend className="mb-2 text-sm font-medium">
        {intl.formatMessage({ id: "feeds.mode_legend", defaultMessage: "Each new draft" })}
      </legend>
      {FEED_MODES.map((mode) => (
        <label key={mode} className="flex items-start gap-2 text-sm pointer-coarse:py-1.5" htmlFor={`${idPrefix}-mode-${mode}`}>
          <input
            id={`${idPrefix}-mode-${mode}`}
            type="radio"
            name={`${idPrefix}-mode`}
            className="mt-1 accent-current"
            checked={value === mode}
            disabled={disabled}
            onChange={() => onChange(mode)}
            data-testid={`${idPrefix}-mode-${mode}`}
          />
          <span className="flex min-w-0 flex-col">
            <span>{modeLabel(intl, mode)}</span>
            <span className="text-xs text-muted-foreground">{modeHint(intl, mode)}</span>
            {slotsOff && mode !== "draft" && (
              <span className="text-xs text-wait-text" data-testid={`${idPrefix}-mode-${mode}-slots-off`}>
                {intl.formatMessage({
                  id: "feeds.mode.slots_off_hint",
                  defaultMessage: "Posting slots are off for a chosen channel: it gets a plain draft.",
                })}
              </span>
            )}
          </span>
        </label>
      ))}
    </fieldset>
  );
}
