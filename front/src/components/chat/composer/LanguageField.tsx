"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";
import { useIntl } from "react-intl";

import type { FormatOption } from "@/components/studio/workspace/types";
import { useIsMobile } from "@/hooks/useIsMobile";
import { cn } from "@/lib/utils";
import { languageDisplayName } from "@/utils/languageName";

import { MultiSegmentGroup, SegmentGroup, type SegmentOption } from "./settings";
import { SearchField } from "./settings/SearchField";

interface LanguageFieldProps {
  options: FormatOption[];
  /** The chosen languages (several: one post in each); a single select has one or none. */
  selected: FormatOption[];
  /** Several at once, up to this many; absent: one. */
  max?: number;
  onToggle: (option: FormatOption) => void;
  onClear: () => void;
}

const AUTO = "";

/** The languages in the row, between Auto and All: one row, always these. */
const ROW = ["en", "es", "fr", "de"];

/**
 * The language: one row — Auto, English, Spanish, French, German, All. "All" opens the whole
 * list with a search in the same place; a language chosen there shows on "All" itself (its
 * name, or how many), so the row never wraps.
 */
export function LanguageField({ options, selected, max, onToggle, onClear }: LanguageFieldProps) {
  const intl = useIntl();
  const isMobile = useIsMobile();
  const [all, setAll] = useState(false);
  const [query, setQuery] = useState("");
  const allButton = useRef<HTMLButtonElement>(null);
  const wasAll = useRef(false);
  const search = useRef<HTMLInputElement>(null);

  // The control that swaps the list hands its focus on: into the search (a phone: to "Show fewer",
  // its keyboard down), and back to "All".
  const fewerButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (all) (isMobile ? fewerButton : search).current?.focus();
    else if (wasAll.current) allButton.current?.focus();
    wasAll.current = all;
  }, [all, isMobile]);

  const name = (option: FormatOption) => languageDisplayName(intl, option.slug, option.name);
  const isOn = (option: FormatOption) => selected.some((one) => one.slug === option.slug);
  const row = ROW.map((slug) => options.find((option) => option.slug === slug)).filter((option): option is FormatOption => !!option);
  const elsewhere = selected.filter((option) => !ROW.includes(option.slug));
  const words = query.trim().toLocaleLowerCase();
  const found = words ? options.filter((option) => `${name(option)} ${option.name}`.toLocaleLowerCase().includes(words)) : options;
  const listed = all ? [...found].sort((a, b) => name(a).localeCompare(name(b), intl.locale)) : row;
  const autoLabel = intl.formatMessage({ id: "studio.composer.format_auto", defaultMessage: "Auto" });
  const allLabel = intl.formatMessage({ id: "studio.composer.language_all", defaultMessage: "All" });

  const pick = (slug: string) => {
    const option = options.find((one) => one.slug === slug);
    if (option) onToggle(option);
  };
  const segments: SegmentOption[] = listed.map((option) => ({
    value: option.slug,
    label: name(option),
    disabled: !!max && !isOn(option) && selected.length >= max,
  }));
  const track = {
    minItemWidth: "5.25rem",
    // The row is one grid of this track's segments and "All": equal widths, the phone's in threes.
    className: all ? "min-w-0 flex-1 bg-transparent p-0" : "contents",
  };

  return (
    <div className="flex flex-col gap-1.5">
      {all && (
        <SearchField
          ref={search}
          value={query}
          onChange={setQuery}
          label={intl.formatMessage({ id: "studio.composer.language_search", defaultMessage: "Search languages" })}
          data-testid="composer-language-search"
        />
      )}
      <div
        data-testid="composer-language-track"
        className={cn(
          "gap-1 rounded-md bg-seg-track p-0.5",
          all ? "flex max-h-48 overflow-y-auto overscroll-contain" : isMobile ? "grid grid-cols-3" : "grid",
        )}
        style={all || isMobile ? undefined : { gridTemplateColumns: `repeat(${row.length + 2}, minmax(0, 1fr))` }}
      >
        {all && listed.length === 0 ? (
          <p role="status" className="flex-1 px-3 py-2.5 text-center text-xs text-dim">
            {intl.formatMessage({ id: "studio.composer.language_no_match", defaultMessage: "No language matches “{query}”" }, { query: query.trim() })}
          </p>
        ) : max ? (
          <MultiSegmentGroup
            {...track}
            options={segments}
            values={selected.map((option) => option.slug)}
            onToggle={pick}
            clearOption={words ? undefined : { label: autoLabel, onClear }}
          />
        ) : (
          <SegmentGroup
            {...track}
            options={words ? segments : [{ value: AUTO, label: autoLabel }, ...segments]}
            value={selected[0]?.slug ?? AUTO}
            onChange={(slug) => (slug === AUTO ? onClear() : pick(slug))}
          />
        )}
        {!all && options.length > row.length && (
          <button
            ref={allButton}
            type="button"
            aria-expanded={false}
            onClick={() => setAll(true)}
            data-testid="composer-language-all"
            data-state={elsewhere.length > 0 ? "on" : "off"}
            aria-label={elsewhere.length > 0
              ? intl.formatMessage({ id: "studio.composer.language_all_chosen", defaultMessage: "All languages, chosen: {names}" }, { names: elsewhere.map(name).join(", ") })
              : intl.formatMessage({ id: "studio.composer.language_all_label", defaultMessage: "All languages" })}
            className={cn(
              MORE,
              "min-w-0 justify-center px-1",
              elsewhere.length > 0 && "bg-seg-on text-ink shadow-seg-on hover:bg-seg-on",
            )}
          >
            <span className="min-w-0 truncate">
              {elsewhere.length === 1 ? name(elsewhere[0]) : elsewhere.length > 1 ? `${allLabel} · ${elsewhere.length}` : allLabel}
            </span>
            <ChevronDown className="size-3.5 shrink-0" aria-hidden />
          </button>
        )}
      </div>
      {all && (
        <button
          ref={fewerButton}
          type="button"
          aria-expanded
          onClick={() => {
            setQuery("");
            setAll(false);
          }}
          data-testid="composer-language-fewer"
          className={cn(MORE, "self-start")}
        >
          {intl.formatMessage({ id: "studio.composer.language_fewer", defaultMessage: "Show fewer" })}
          <ChevronUp className="size-3.5" aria-hidden />
        </button>
      )}
    </div>
  );
}

const MORE =
  "flex min-h-8 pointer-coarse:min-h-10 cursor-pointer items-center gap-1 rounded-md px-2.5 text-[13px] text-dim outline-none transition-colors " +
  "hover:bg-glass-hover hover:text-ink focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring";
