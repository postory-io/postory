"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import { Loader2 } from "lucide-react";
import { FormattedMessage, useIntl } from "react-intl";
import { toast } from "sonner";
import { useAccessState } from "@/hooks/useAccessState";

import {
  getCreatorSettings,
  updateCreatorSettings,
} from "@/services/creator-settings";
import type { AgentPreferences, SectionPreferences } from "@/types/creator-settings";
import { PlanNeededNote } from "@/components/billing/plans/PlanNeededNote";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardAction,
  CardContent,
  CardFooter,
} from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";

import { InstructionsCounter, InstructionsSaveStatus } from "./InstructionsSaveStatus";
import {
  MAX_INSTRUCTIONS_CHARS,
  isTooLongRefusal,
  useInstructionsAutosave,
  type InstructionsSaveResult,
} from "./useInstructionsAutosave";

type SectionKey = "assistant_preferences" | "writer_preferences";

const sectionTooLong = (section: SectionPreferences) => section.content.length > MAX_INSTRUCTIONS_CHARS;

const DEFAULT_PREFERENCES: AgentPreferences = {
  assistant_preferences: { content: "", enabled: true },
  writer_preferences: { content: "", enabled: true },
};

export function AIInstructionsSettings() {
  const intl = useIntl();
  const { isReadOnly } = useAccessState();
  const [preferences, setPreferences] =
    useState<AgentPreferences>(DEFAULT_PREFERENCES);
  const [isLoading, setIsLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [savingSection, setSavingSection] = useState<string | null>(null);

  // Save only this section; another tab may have changed instructions or local opt-in.
  const persist = async (key: SectionKey, section: SectionPreferences, auto: boolean): Promise<InstructionsSaveResult> => {
    if (!auto) setSavingSection(key);
    try {
      await updateCreatorSettings({ [key]: section });
      if (!auto) toast.success(intl.formatMessage({ id: "settings.ai.saved", defaultMessage: "Settings saved" }));
      return "saved";
    } catch (err) {
      if (isTooLongRefusal(err)) return "too_long";
      console.error("Failed to save settings:", err);
      toast.error(intl.formatMessage({ id: "settings.ai.save_failed", defaultMessage: "Failed to save settings" }));
      return "failed";
    } finally {
      if (!auto) setSavingSection(null);
    }
  };
  // Nothing saves before the load lands, or after it failed: the form holds
  // the defaults then, and a save would wipe what the server has.
  const saveOff = isLoading || loadFailed || isReadOnly;
  const assistant = useInstructionsAutosave({
    value: preferences.assistant_preferences,
    save: (section, auto) => persist("assistant_preferences", section, auto),
    tooLong: sectionTooLong,
    disabled: saveOff,
  });
  const writer = useInstructionsAutosave({
    value: preferences.writer_preferences,
    save: (section, auto) => persist("writer_preferences", section, auto),
    tooLong: sectionTooLong,
    disabled: saveOff,
  });
  const autosave = { assistant_preferences: assistant, writer_preferences: writer };
  const { markSaved: markAssistantSaved } = assistant;
  const { markSaved: markWriterSaved } = writer;

  // Applied once: the first answer fills the form and later ones are dropped.
  // A second answer (React's dev double effect, or a reload on a new `intl`)
  // landed after the user had started typing and put the server's older text
  // back, which the next autosave then wrote over theirs.
  // Every state write sits in a promise callback, never in the effect's own
  // body (`react-hooks/set-state-in-effect`).
  const loaded = useRef(false);
  const intlRef = useRef(intl);
  useEffect(() => {
    intlRef.current = intl;
  });
  const loadSettings = useCallback(
    () =>
      getCreatorSettings()
        .then((data) => {
          if (loaded.current) return;
          loaded.current = true;
          markAssistantSaved(data.agent_preferences.assistant_preferences);
          markWriterSaved(data.agent_preferences.writer_preferences);
          setPreferences(data.agent_preferences);
          setLoadFailed(false);
          setIsLoading(false);
        })
        .catch((err) => {
          if (loaded.current) return;
          setLoadFailed(true);
          setIsLoading(false);
          console.error("Failed to load AI instructions:", err);
          toast.error(intlRef.current.formatMessage({ id: "settings.ai.load_failed", defaultMessage: "Failed to load AI instructions" }));
        }),
    [markAssistantSaved, markWriterSaved],
  );

  useEffect(() => {
    void loadSettings();
  }, [loadSettings]);

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-12">
        <Loader2 className="size-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  // The form holds the defaults here, not what the server has: no form to type into.
  if (loadFailed) {
    const retry = () => {
      setIsLoading(true);
      void loadSettings();
    };
    return (
      <div className="flex flex-col gap-6">
        <PlanNeededNote />
        <div role="alert" className="flex items-center justify-between gap-4 rounded-2xl border border-destructive/30 p-4 text-sm">
          <span>{intl.formatMessage({ id: "settings.ai.load_failed", defaultMessage: "Failed to load AI instructions" })}</span>
          <Button variant="outline" onClick={retry}>
            {intl.formatMessage({ id: "mcp.manage.retry", defaultMessage: "Retry" })}
          </Button>
        </div>
      </div>
    );
  }

  const renderSection = (
    key: SectionKey,
    title: string,
    description: string,
    placeholder: string,
  ) => {
    const data = preferences[key];
    const isSaving = savingSection === key;
    const { state, flush } = autosave[key];
    return (
      <Card>
        <CardHeader>
          <div>
            <CardTitle>{title}</CardTitle>
            <CardDescription className="mt-2">{description}</CardDescription>
          </div>
          <CardAction>
            <Switch
              checked={data.enabled}
              disabled={isReadOnly}
              onCheckedChange={(checked) => {
                const next = { ...data, enabled: checked };
                setPreferences((prev) => ({ ...prev, [key]: { ...prev[key], enabled: checked } }));
                void flush(true, next);
              }}
            />
          </CardAction>
        </CardHeader>
        <CardContent className="space-y-1.5">
          <Textarea
            value={data.content}
            onChange={(e) =>
              setPreferences((prev) => ({
                ...prev,
                [key]: { ...prev[key], content: e.target.value },
              }))
            }
            onBlur={() => void flush(true)}
            placeholder={placeholder}
            disabled={!data.enabled || isReadOnly}
            maxLength={MAX_INSTRUCTIONS_CHARS}
            rows={5}
          />
          <InstructionsCounter length={data.content.length} />
        </CardContent>
        <CardFooter className="gap-3">
          <Button onClick={() => void flush(false)} disabled={saveOff || isSaving} size="sm">
            {isSaving && <Loader2 className="size-4 animate-spin mr-2" />}
            <FormattedMessage id="settings.ai.save" defaultMessage="Save" />
          </Button>
          <InstructionsSaveStatus state={state} />
        </CardFooter>
      </Card>
    );
  };

  return (
    <div className="flex flex-col gap-6">
      <PlanNeededNote />
      {renderSection(
        "assistant_preferences",
        intl.formatMessage({ id: "settings.ai.assistant_title", defaultMessage: "Assistant Instructions" }),
        intl.formatMessage({
          id: "settings.ai.assistant_description",
          defaultMessage:
            "How the assistant talks to you in chat: its language, tone, how much detail.",
        }),
        intl.formatMessage({
          id: "settings.ai.assistant_placeholder",
          defaultMessage: "e.g. Call me John. Ask me follow-up questions if you need more info.",
        }),
      )}
      {renderSection(
        "writer_preferences",
        intl.formatMessage({ id: "settings.ai.writer_title", defaultMessage: "Writer Instructions" }),
        intl.formatMessage({
          id: "settings.ai.writer_description",
          defaultMessage:
            "How your posts are written, on every account. An account's own instructions add to these.",
        }),
        intl.formatMessage({
          id: "settings.ai.writer_placeholder",
          defaultMessage:
            "e.g. Keep sentences short. Leave a blank line between paragraphs. Use 2–3 emojis in each post.",
        }),
      )}
    </div>
  );
}
