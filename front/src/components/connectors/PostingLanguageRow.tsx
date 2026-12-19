"use client";

import { useEffect } from "react";
import { useIntl } from "react-intl";

import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectSeparator, SelectTrigger, SelectValue } from "@/components/ui/select";
import { getAccountSettings } from "@/services/connectors";
import type { AccountSettingsResponse, AccountSettingsUpdate } from "@/types/connector";
import { languageDisplayName } from "@/utils/languageName";

/**
 * The languages offered: English names, as the server stores and the writers read them
 * (`account_language.set_user_language`), each with the code its shown name is read by. The
 * account's own language is added when it is not one of them.
 */
const LANGUAGE_CODES: Readonly<Record<string, string>> = {
  English: "en", Ukrainian: "uk", Spanish: "es", Portuguese: "pt", German: "de", French: "fr", Italian: "it", Polish: "pl",
  Dutch: "nl", Turkish: "tr", Japanese: "ja", Korean: "ko", Chinese: "zh", Hindi: "hi", Indonesian: "id", Arabic: "ar",
};
const LANGUAGES = Object.keys(LANGUAGE_CODES);

/** The value of "Detect from posts" in the list (never a language name). */
const DETECT = "__detect__";
/** The posts a read needs (back `account_language.MIN_POSTS`): under it "Detect" could read nothing. */
const READ_MIN_POSTS = 5;
const READ_POLL_MS = 4000;
const READ_POLLS = 5;

interface PostingLanguageRowProps {
  connectionId: string;
  settings: AccountSettingsResponse;
  setSettings: React.Dispatch<React.SetStateAction<AccountSettingsResponse | null>>;
  save: (update: AccountSettingsUpdate) => unknown;
  readOnly?: boolean;
}

/**
 * "Posts in" on the Writing profile card: the language new posts are written
 * in unless a request names another. Read from the account's posts with the writing profile,
 * or set here by the user — then no read changes it. A first view of an account never read
 * starts a read on the server (`posting_language_reading`); the row reads the settings again
 * until it lands.
 */
export function PostingLanguageRow({ connectionId, settings, setSettings, save, readOnly = false }: PostingLanguageRowProps) {
  const intl = useIntl();
  const language = settings.posting_language ?? null;
  const byUser = settings.posting_language_source === "user";
  const reading = !!settings.posting_language_reading && !settings.posting_language_at;
  const canDetect = byUser && settings.voice_buildable !== false && settings.voice_post_count >= READ_MIN_POSTS;

  useEffect(() => {
    if (!reading) return;
    let polls = 0;
    const timer = window.setInterval(() => {
      polls += 1;
      getAccountSettings(connectionId)
        .then((fresh) => {
          if (!fresh.posting_language_at && polls < READ_POLLS) return;
          window.clearInterval(timer);
          setSettings((prev) =>
            prev
              ? {
                  ...prev,
                  posting_language: fresh.posting_language,
                  posting_language_source: fresh.posting_language_source,
                  posting_language_at: fresh.posting_language_at,
                  posting_language_reading: false,
                }
              : prev,
          );
        })
        .catch((err) => console.error("Failed to read the posting language:", err));
      if (polls >= READ_POLLS) window.clearInterval(timer);
    }, READ_POLL_MS);
    return () => window.clearInterval(timer);
  }, [connectionId, reading, setSettings]);

  const options = language && !LANGUAGES.includes(language) ? [language, ...LANGUAGES] : LANGUAGES;
  const placeholder = reading
    ? intl.formatMessage({ id: "connectors.voice.language_reading", defaultMessage: "Reading posts…" })
    : language === ""
      ? intl.formatMessage({ id: "connectors.voice.language_mixed", defaultMessage: "Mixed" })
      : settings.voice_buildable === false
        ? intl.formatMessage({ id: "connectors.voice.language_not_set", defaultMessage: "Not set" })
        : intl.formatMessage({ id: "connectors.voice.language_not_read", defaultMessage: "Not read yet" });
  const note = byUser
    ? intl.formatMessage({ id: "connectors.voice.language_by_user", defaultMessage: "Set by you" })
    : language
      ? intl.formatMessage({ id: "connectors.voice.language_detected", defaultMessage: "Detected from your posts" })
      : null;

  const choose = (value: string) => {
    const update: AccountSettingsUpdate = { posting_language: value === DETECT ? null : value };
    setSettings((prev) =>
      prev
        ? {
            ...prev,
            posting_language: value === DETECT ? null : value,
            posting_language_source: value === DETECT ? null : "user",
          }
        : prev,
    );
    void save(update);
  };

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5" data-testid="posting-language">
      <Label htmlFor="posting-language" className="text-sm">
        {intl.formatMessage({ id: "connectors.voice.language_label", defaultMessage: "Posts in" })}
      </Label>
      <Select value={language || undefined} onValueChange={choose} disabled={readOnly}>
        <SelectTrigger id="posting-language" size="sm" className="w-44">
          <SelectValue placeholder={placeholder} />
        </SelectTrigger>
        <SelectContent>
          {canDetect && (
            <>
              <SelectItem value={DETECT}>
                {intl.formatMessage({ id: "connectors.voice.language_detect", defaultMessage: "Detect from posts" })}
              </SelectItem>
              <SelectSeparator />
            </>
          )}
          {options.map((name) => (
            <SelectItem key={name} value={name}>
              {LANGUAGE_CODES[name] ? languageDisplayName(intl, LANGUAGE_CODES[name], name) : name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {note && <span className="text-xs text-muted-foreground">{note}</span>}
    </div>
  );
}
