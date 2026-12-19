"use client";

import { useIntl, type IntlShape } from "react-intl";

/**
 * The built style profile on the AI-profile tab, drawn from the structured
 * `voice_profile` (back `services/voice_profile.build_voice_profile`) with
 * labels in the app locale. The server's English text
 * (`voice_profile_text`) stays what the writer model reads and what "Edit"
 * starts from; the model's descriptions are shown as written.
 */

/** The model's fields, in the server text's order (`voice_profile.VOICE_FIELDS`). */
const FIELDS = ["tone", "punctuation", "casing", "length", "emoji", "hashtags"] as const;
type Field = (typeof FIELDS)[number];

function fieldLabel(intl: IntlShape, field: Field): string {
  switch (field) {
    case "tone":
      return intl.formatMessage({ id: "connectors.voice.field_tone", defaultMessage: "Tone" });
    case "punctuation":
      return intl.formatMessage({ id: "connectors.voice.field_punctuation", defaultMessage: "Punctuation" });
    case "casing":
      return intl.formatMessage({ id: "connectors.voice.field_casing", defaultMessage: "Casing" });
    case "length":
      return intl.formatMessage({ id: "connectors.voice.field_length", defaultMessage: "Length" });
    case "emoji":
      return intl.formatMessage({ id: "connectors.voice.field_emoji", defaultMessage: "Emoji" });
    case "hashtags":
      return intl.formatMessage({ id: "connectors.voice.field_hashtags", defaultMessage: "Hashtags" });
  }
}

const text = (value: unknown): string => (typeof value === "string" ? value.trim() : "");
const texts = (value: unknown): string[] =>
  Array.isArray(value) ? value.map(text).filter(Boolean) : [];
const num = (value: unknown): number => (typeof value === "number" && Number.isFinite(value) ? value : 0);

/** True when the profile has something to draw; else the caller falls back to the text. */
export function hasStructuredVoice(profile: Record<string, unknown> | null | undefined): boolean {
  return !!profile && FIELDS.some((field) => text(profile[field]));
}

export function VoiceProfileBody({ profile }: { profile: Record<string, unknown> }) {
  const intl = useIntl();
  const fields = FIELDS.map((field) => [field, text(profile[field])] as const).filter(([, value]) => value);
  const phrases = texts(profile.phrases);
  const examples = texts(profile.examples);
  const counters =
    profile.counters && typeof profile.counters === "object" ? (profile.counters as Record<string, unknown>) : null;
  const sample = num(profile.sample_size);
  const pct = (value: unknown) => intl.formatNumber(num(value), { style: "percent", maximumFractionDigits: 0 });

  return (
    <div
      className="space-y-3 rounded-md border border-input px-4 py-3 text-sm leading-relaxed"
      data-testid="voice-profile-text"
    >
      <dl className="space-y-1.5">
        {fields.map(([field, value]) => (
          <div key={field}>
            <dt className="inline font-medium text-foreground">
              {intl.formatMessage(
                { id: "connectors.voice.field_label", defaultMessage: "{label}:" },
                { label: fieldLabel(intl, field) },
              )}{" "}
            </dt>
            <dd className="inline text-foreground-secondary">{value}</dd>
          </div>
        ))}
      </dl>
      {counters && sample > 0 && (
        <p className="text-muted-foreground" data-testid="voice-measured">
          {intl.formatMessage(
            {
              id: "connectors.voice.measured",
              defaultMessage:
                "Measured over {count, plural, one {# post} other {# posts}}: about {chars, number} characters per post, emoji in {emoji} of posts, hashtags in {hashtags}, ALL CAPS in {caps}.",
            },
            {
              count: sample,
              chars: Math.round(num(counters.avg_length)),
              emoji: pct(counters.pct_with_emoji),
              hashtags: pct(counters.pct_with_hashtag),
              caps: pct(counters.pct_all_caps),
            },
          )}
        </p>
      )}
      {phrases.length > 0 && (
        <div>
          <p className="font-medium text-foreground">
            {intl.formatMessage({ id: "connectors.voice.phrases", defaultMessage: "Typical phrases" })}
          </p>
          <ul className="mt-1.5 flex flex-wrap gap-1.5">
            {phrases.map((phrase) => (
              <li
                key={phrase}
                className="rounded-full border border-border px-2.5 py-0.5 text-xs text-foreground-secondary [overflow-wrap:anywhere]"
              >
                {phrase}
              </li>
            ))}
          </ul>
        </div>
      )}
      {examples.length > 0 && (
        <div>
          <p className="font-medium text-foreground">
            {intl.formatMessage({ id: "connectors.voice.examples", defaultMessage: "Example posts" })}
          </p>
          <ul className="mt-1.5 space-y-2">
            {examples.map((example) => (
              <li
                key={example}
                className="whitespace-pre-wrap border-l-2 border-border pl-3 text-muted-foreground [overflow-wrap:anywhere]"
              >
                {example}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
