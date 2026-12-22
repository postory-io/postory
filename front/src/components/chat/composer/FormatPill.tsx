"use client";

import { AlignLeft, ChevronDown } from "lucide-react";
import { useIntl, type IntlShape, type MessageDescriptor } from "react-intl";

import type { FormatOption, StudioFormatChoices, StudioFormatValue } from "@/components/studio/workspace/types";
import { useIsMobile } from "@/hooks/useIsMobile";
import { useRoomySide } from "@/hooks/useRoomySide";
import { hasPlatformBadge, PlatformBadge } from "@/components/ui/platform-badge";
import { languageDisplayName } from "@/utils/languageName";
import { postTypeName } from "@/utils/postTypeLabel";

import { cn } from "@/lib/utils";

import { FormatGlyph } from "./FormatGlyph";
import { TOOL_PILL } from "./glass";
import { LanguageField } from "./LanguageField";
import { SegmentGroup, SettingsPanel, SettingsSection, type SegmentColumns, type SegmentOption } from "./settings";

export interface FormatPillProps {
  value: StudioFormatValue;
  choices: StudioFormatChoices;
  onChange: (value: StudioFormatValue) => void;
  disabled?: boolean;
  /** Several languages at once (one post per language): the language field
   *  toggles these instead of picking `value.language`. */
  languages?: {
    selected: FormatOption[];
    max: number;
    onToggle: (option: FormatOption) => void;
    onClear: () => void;
  };
  /** The fields this composer configures (default every one): the Post assistant
   *  writes nothing until asked, so it shows only the language. The model has its own pill. */
  fields?: Array<keyof StudioFormatValue>;
}

const ALL_FIELDS: Array<keyof StudioFormatValue> = ["postType", "length", "language", "model"];
/** What the pill sets: the model is the ModelPill's. */
const PILL_FIELDS: Array<keyof StudioFormatValue> = ["postType", "length", "language"];

/** What each post format is, in one line, by its backend slug; a format without one shows its name alone. */
const FORMAT_HINTS: Record<string, MessageDescriptor> = {
  "": { id: "studio.composer.format_hint_auto", defaultMessage: "Postory picks the format" },
  one_liner: { id: "studio.composer.format_hint_one_liner", defaultMessage: "One punchy sentence" },
  thread: { id: "studio.composer.format_hint_thread", defaultMessage: "2–5 connected posts" },
  listicle: { id: "studio.composer.format_hint_listicle", defaultMessage: "A numbered list" },
};

/** The network a length is named after, shown by its mark beside the number. */
const LENGTH_NETWORK: Record<string, string> = { "280": "x", "300": "bluesky", "500": "threads" };

/** Each field's name, the panel's section heading and the full summary's label. */
const FIELD_LABELS: Record<keyof StudioFormatValue, MessageDescriptor> = {
  postType: { id: "studio.composer.format_post_type", defaultMessage: "Post format" },
  length: { id: "studio.composer.format_length", defaultMessage: "Length" },
  language: { id: "studio.composer.format_language", defaultMessage: "Language" },
  model: { id: "studio.composer.format_model", defaultMessage: "Model" },
};

/** The option keeps the backend's English name (what the chat sends); this is only what we show. */
function formatOptionName(intl: IntlShape, key: keyof StudioFormatValue, option: FormatOption): string {
  return key === "postType" ? postTypeName(intl, option.slug, option.name)
    : key === "language" ? languageDisplayName(intl, option.slug, option.name)
      : option.name;
}

/**
 * The pill's words for a format — "Thread · 280 · EN+UK · Sonnet 5.6" — and its
 * labelled full form: every shown field in order, by its short word; fields left
 * on Auto next to each other read as one "auto" so it stays short.
 */
export function formatSummary(
  intl: IntlShape,
  value: StudioFormatValue,
  /** Several languages at once: these, joined by "+", instead of `value.language`. */
  selectedLanguages?: FormatOption[],
  shown: Array<keyof StudioFormatValue> = ALL_FIELDS,
): { summary: string; fullSummary: string } {
  const { formatMessage } = intl;
  const word = (key: keyof StudioFormatValue, option: FormatOption | null) =>
    (!option ? null : (option.short ?? formatOptionName(intl, key, option)));
  const auto = formatMessage({ id: "studio.composer.format_auto", defaultMessage: "Auto" });
  // The pill's own word for a field left on Auto, lower case after its "Post format:" label.
  const autoWord = formatMessage({ id: "studio.composer.format_auto_word", defaultMessage: "auto" });
  const languageWord = selectedLanguages
    ? selectedLanguages.map((option) => word("language", option)).join("+") || null
    : word("language", value.language);
  const keys = ALL_FIELDS.filter((key) => shown.includes(key));
  const fieldWord = (key: keyof StudioFormatValue) => (key === "language" ? languageWord : word(key, value[key]));
  const summary = keys
    .map((key) => fieldWord(key) ?? autoWord)
    .filter((part, index, parts) => !(part === autoWord && parts[index - 1] === autoWord))
    .join(" · ");
  const fullSummary = keys.map((key) => `${formatMessage(FIELD_LABELS[key])}: ${fieldWord(key) ?? auto}`).join(" · ");
  return { summary, fullSummary };
}

/** One row of lengths; a phone's takes two past five. */
function lengthColumns(count: number, isMobile: boolean): SegmentColumns {
  if (isMobile && count > 5) return count === 6 ? 3 : 4;
  return count > 6 ? "auto" : (count as SegmentColumns);
}

/** The pill's short words: only what is set, so a composer left on Auto reads as one word. */
function pillWords(intl: IntlShape, value: StudioFormatValue, languages: FormatOption[], shown: Array<keyof StudioFormatValue>): string {
  const parts: string[] = [];
  if (shown.includes("postType") && value.postType) parts.push(formatOptionName(intl, "postType", value.postType));
  if (shown.includes("length") && value.length) parts.push(value.length.short ?? value.length.name);
  if (shown.includes("language") && languages.length > 0) {
    const short = languages.map((option) => option.short ?? option.name);
    parts.push(short.length > 2 ? `${short[0]} +${short.length - 1}` : short.join("+"));
  }
  return parts.join(" · ");
}

/**
 * The composer's format pill: an icon and only what is set ("Thread · 280 · EN"), "Auto"
 * while nothing is; its full words in the hint. Its panel (a popover, a bottom sheet
 * on a phone) holds the post format as small pictured cards, the length and the language.
 */
export function FormatPill({ value, choices, onChange, disabled, languages, fields = PILL_FIELDS }: FormatPillProps) {
  const intl = useIntl();
  // Opens on the side with more room: downward under the start page's hero, upward over a chat's docked composer.
  const { ref: triggerRef, side: panelSide, measure: measureSide } = useRoomySide();
  const { formatMessage } = intl;
  const isMobile = useIsMobile();
  const shown = PILL_FIELDS.filter((key) => fields.includes(key));
  if (shown.length === 0) return null;

  const auto = formatMessage({ id: "studio.composer.format_auto", defaultMessage: "Auto" });
  const chosenLanguages = languages?.selected ?? (value.language ? [value.language] : []);
  const words = pillWords(intl, value, chosenLanguages, shown);
  const { fullSummary } = formatSummary(intl, value, languages?.selected, shown);
  const label = formatMessage({ id: "studio.composer.format_label", defaultMessage: "Post settings: {summary}" }, { summary: fullSummary });
  const set = (key: "postType" | "length", options: FormatOption[]) => (slug: string) =>
    onChange({ ...value, [key]: slug === AUTO ? null : options.find((option) => option.slug === slug) ?? null });

  const formats: SegmentOption[] = [null, ...choices.postTypes].map((option) => {
    const slug = option?.slug ?? AUTO;
    const hint = FORMAT_HINTS[slug];
    return {
      value: slug,
      label: option ? formatOptionName(intl, "postType", option) : auto,
      icon: <FormatGlyph slug={slug} />,
      ...(hint ? { hint: formatMessage(hint) } : {}),
    };
  });
  const lengths: SegmentOption[] = [
    { value: AUTO, label: auto },
    ...choices.lengths.map((option) => {
      const network = LENGTH_NETWORK[option.slug];
      const number = Number(option.slug);
      return {
        value: option.slug,
        label: Number.isFinite(number) ? intl.formatNumber(number) : option.name,
        name: option.name,
        ...(hasPlatformBadge(network) ? { icon: <PlatformBadge platform={network} size={14} iconSize={8} /> } : {}),
      };
    }),
  ];

  return (
    <SettingsPanel
      title={formatMessage({ id: "studio.composer.format_title", defaultMessage: "Post settings" })}
      tooltip={fullSummary}
      disabled={disabled}
      align="start"
      side={panelSide}
      onOpenChange={(next) => { if (next) measureSide(); }}
      className="gap-y-4"
      trigger={
        <button
          ref={triggerRef}
          type="button"
          data-testid="composer-format-pill"
          disabled={disabled}
          aria-label={label}
          className={cn(TOOL_PILL, "max-w-72")}
        >
          <AlignLeft className="size-4 shrink-0" aria-hidden />
          <span className="min-w-0 truncate">
            {words || auto}
          </span>
          <ChevronDown className="size-3.5 shrink-0 text-faint" aria-hidden />
        </button>
      }
    >
      {shown.includes("postType") && (
        <SettingsSection label={formatMessage(FIELD_LABELS.postType)} data-testid="composer-format-postType">
          <SegmentGroup
            variant="card"
            options={formats}
            value={value.postType?.slug ?? AUTO}
            columns={isMobile || formats.length > 4 ? 2 : "auto"}
            onChange={set("postType", choices.postTypes)}
          />
        </SettingsSection>
      )}
      {shown.includes("length") && (
        <SettingsSection
          label={formatMessage(FIELD_LABELS.length)}
          aside={formatMessage({ id: "studio.composer.length_aside", defaultMessage: "Auto fits each network" })}
          data-testid="composer-format-length"
        >
          <SegmentGroup
            options={lengths}
            value={value.length?.slug ?? AUTO}
            columns={lengthColumns(lengths.length, !!isMobile)}
            minItemWidth="4.25rem"
            onChange={set("length", choices.lengths)}
          />
        </SettingsSection>
      )}
      {shown.includes("language") && (
        <SettingsSection
          label={formatMessage(FIELD_LABELS.language)}
          aside={languages ? formatMessage({ id: "studio.composer.language_aside", defaultMessage: "Up to {max}, one post in each" }, { max: languages.max }) : undefined}
          data-testid="composer-format-language"
        >
          <LanguageField
            options={choices.languages}
            selected={chosenLanguages}
            max={languages?.max}
            onToggle={(option) => (languages ? languages.onToggle(option) : onChange({ ...value, language: option }))}
            onClear={() => (languages ? languages.onClear() : onChange({ ...value, language: null }))}
          />
        </SettingsSection>
      )}
    </SettingsPanel>
  );
}

/** The Auto option's value: no backend slug is empty. */
const AUTO = "";
