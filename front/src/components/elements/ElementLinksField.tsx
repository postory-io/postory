"use client";

import { useId } from "react";
import { Check } from "lucide-react";
import { useIntl } from "react-intl";

import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { cn } from "@/lib/utils";
import { ELEMENT_LOCATIONS_MAX, type Element, type ElementCategory } from "@/types/elements";

/** What an element links to: a character's voice, places and props; a voice's, a place's or a prop's characters. */
export interface ElementLinks {
  /** A character's voice id; "" none. */
  voice: string;
  locations: string[];
  props: string[];
  characters: string[];
}

export type ElementLinkErrors = Partial<Record<keyof ElementLinks, string>>;

/** Which links a category takes: a character its voice, places and props; a voice, a location or a prop its characters. */
export function linkKinds(category: ElementCategory | null): (keyof ElementLinks)[] {
  if (category === "character") return ["voice", "locations", "props"];
  if (category === "voice" || category === "location" || category === "prop") return ["characters"];
  return [];
}

const NONE = "none";

/**
 * The element's links, under its files: a character picks its voice (one, or none), its places and its props; a voice, a
 * location or a prop picks the characters it belongs to. None of that kind saved yet: one quiet line, never a block.
 */
export function ElementLinksField({ category, elements, selfId, value, errors, onChange }: {
  category: ElementCategory | null;
  /** The user's elements: the options. */
  elements: Element[];
  /** The element being edited, never its own option. */
  selfId?: string;
  value: ElementLinks;
  errors: ElementLinkErrors;
  onChange: (next: ElementLinks) => void;
}) {
  const intl = useIntl();
  const kinds = linkKinds(category);
  if (kinds.length === 0) return null;
  const of = (kind: ElementCategory) => elements.filter((item) => item.category === kind && item.id !== selfId);

  if (category === "character") {
    return (
      <>
        <VoicePicker
          options={of("voice")}
          value={value.voice}
          error={errors.voice}
          onChange={(voice) => onChange({ ...value, voice })}
        />
        <ChipsPicker
          testId="element-locations"
          label={intl.formatMessage({ id: "elements.form.locations", defaultMessage: "Locations" })}
          hint={intl.formatMessage({ id: "elements.form.locations_hint", defaultMessage: "Its places. The chat asks which one to use." })}
          none={intl.formatMessage({ id: "elements.form.no_locations", defaultMessage: "No locations yet" })}
          options={of("location")}
          value={value.locations}
          max={ELEMENT_LOCATIONS_MAX}
          error={errors.locations}
          onChange={(locations) => onChange({ ...value, locations })}
        />
        <ChipsPicker
          testId="element-props"
          label={intl.formatMessage({ id: "elements.form.props", defaultMessage: "Props" })}
          hint={intl.formatMessage({ id: "elements.form.props_hint", defaultMessage: "Its clothes and things. Used when you name one." })}
          none={intl.formatMessage({ id: "elements.form.no_props", defaultMessage: "No props yet" })}
          options={of("prop")}
          value={value.props}
          max={ELEMENT_LOCATIONS_MAX}
          error={errors.props}
          onChange={(props) => onChange({ ...value, props })}
        />
      </>
    );
  }
  return (
    <ChipsPicker
      testId="element-characters"
      label={intl.formatMessage({ id: "elements.form.characters", defaultMessage: "Characters" })}
      hint={category === "voice"
        ? intl.formatMessage({ id: "elements.form.characters_voice_hint", defaultMessage: "Characters who speak in this voice" })
        : category === "prop"
          ? intl.formatMessage({ id: "elements.form.characters_prop_hint", defaultMessage: "The characters this belongs to" })
          : intl.formatMessage({ id: "elements.form.characters_location_hint", defaultMessage: "The characters this place belongs to" })}
      none={intl.formatMessage({ id: "elements.form.no_characters", defaultMessage: "No characters yet" })}
      options={of("character")}
      value={value.characters}
      error={errors.characters}
      onChange={(characters) => onChange({ ...value, characters })}
    />
  );
}

/** A name with its `@slug` muted, truncating as one line. */
function OptionName({ item }: { item: Pick<Element, "name" | "slug"> }) {
  return (
    <span className="flex min-w-0 items-baseline gap-1.5">
      <span className="truncate">{item.name}</span>
      <span className="shrink-0 font-mono text-xs text-faint">@{item.slug}</span>
    </span>
  );
}

function FieldNote({ id, error, hint }: { id: string; error?: string; hint: string }) {
  return error
    ? <p id={id} className="text-xs text-block-text" role="alert">{error}</p>
    : <p id={id} className="text-xs text-muted-foreground">{hint}</p>;
}

function VoicePicker({ options, value, error, onChange }: {
  options: Element[];
  value: string;
  error?: string;
  onChange: (value: string) => void;
}) {
  const intl = useIntl();
  const noteId = useId();
  const label = intl.formatMessage({ id: "elements.form.voice", defaultMessage: "Voice" });
  const hint = intl.formatMessage({ id: "elements.form.voice_hint", defaultMessage: "Used by itself when this character speaks in a video" });
  // A linked voice not in the list (the list is still loading) stays shown by nothing but stays saved.
  const chosen = options.find((option) => option.id === value);
  return (
    <div className="space-y-2" data-testid="element-voice-field">
      <Label htmlFor="element-voice">{label}</Label>
      {options.length === 0 && !value ? (
        <p className="text-xs text-muted-foreground" data-testid="element-voice-none">
          {intl.formatMessage({ id: "elements.form.no_voices", defaultMessage: "No voices yet" })}
        </p>
      ) : (
        <>
          <Select value={value || NONE} onValueChange={(next) => onChange(next === NONE ? "" : next)}>
            <SelectTrigger
              id="element-voice"
              className="h-10 w-full"
              aria-invalid={error ? true : undefined}
              aria-describedby={noteId}
              data-testid="element-voice"
            >
              <SelectValue>
                {chosen ? <OptionName item={chosen} /> : intl.formatMessage({ id: "elements.form.voice_none", defaultMessage: "None" })}
              </SelectValue>
            </SelectTrigger>
            <SelectContent side="bottom" className="max-w-[min(32rem,calc(100vw-2rem))]" data-testid="element-voice-options">
              <SelectItem value={NONE} data-testid="element-voice-option-none">
                {intl.formatMessage({ id: "elements.form.voice_none", defaultMessage: "None" })}
              </SelectItem>
              {options.map((option) => (
                <SelectItem key={option.id} value={option.id} data-testid={`element-voice-option-${option.slug}`}>
                  <OptionName item={option} />
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <FieldNote id={noteId} error={error} hint={hint} />
        </>
      )}
    </div>
  );
}

/** Several of the user's elements, each a chip that toggles. */
function ChipsPicker({ testId, label, hint, none, options, value, max, error, onChange }: {
  testId: string;
  label: string;
  hint: string;
  none: string;
  options: Element[];
  value: string[];
  max?: number;
  error?: string;
  onChange: (value: string[]) => void;
}) {
  const labelId = useId();
  const noteId = useId();
  const full = max !== undefined && value.length >= max;
  return (
    <div className="space-y-2" data-testid={`${testId}-field`}>
      <Label id={labelId} asChild><p>{label}</p></Label>
      {options.length === 0 ? (
        <p className="text-xs text-muted-foreground" data-testid={`${testId}-none`}>{none}</p>
      ) : (
        <>
          <div
            role="group"
            aria-labelledby={labelId}
            aria-describedby={noteId}
            className="flex max-h-36 flex-wrap gap-1.5 overflow-y-auto"
            data-testid={testId}
          >
            {options.map((option) => {
              const on = value.includes(option.id);
              return (
                <button
                  key={option.id}
                  type="button"
                  role="checkbox"
                  aria-checked={on}
                  disabled={!on && full}
                  onClick={() => onChange(on ? value.filter((id) => id !== option.id) : [...value, option.id])}
                  data-testid={`${testId}-option`}
                  data-slug={option.slug}
                  className={cn(
                    "tap-target flex h-8 max-w-full min-w-0 cursor-pointer items-center gap-1.5 rounded-full border px-3 text-[13px] text-ink outline-none transition-colors",
                    "focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50",
                    on ? "border-spot-text bg-spot-text/[0.07]" : "border-line2 bg-card hover:border-line",
                  )}
                >
                  {on && <Check className="size-3.5 shrink-0 text-spot-text" aria-hidden />}
                  <OptionName item={option} />
                </button>
              );
            })}
          </div>
          <FieldNote id={noteId} error={error} hint={hint} />
        </>
      )}
    </div>
  );
}
