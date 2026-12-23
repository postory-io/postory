"use client";

import { useIntl } from "react-intl";
import { Loader2, Lock } from "lucide-react";
import { PlanNeededNote } from "@/components/billing/plans/PlanNeededNote";
import { useAccessState } from "@/hooks/useAccessState";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
  CardFooter,
} from "@/components/ui/card";
import {
  CopyButton,
  SettingSection,
} from "@/components/connectors/SettingSection";
import { sharesPublicOnly } from "@/components/connectors/data/publicOnlyText";

import { networkName } from "@/lib/capabilities";
import { accountLabel } from "@/lib/platformNames";
import { VerifiedBadge } from "@/components/ui/verified-badge";
import {
  InstructionsCounter,
  InstructionsSaveStatus,
} from "@/components/settings/InstructionsSaveStatus";
import {
  MAX_INSTRUCTIONS_CHARS,
  useInstructionsAutosave,
  type InstructionsSaveResult,
} from "@/components/settings/useInstructionsAutosave";
import { VoiceProfileCard } from "@/components/connectors/VoiceProfileCard";
import { cloudLines } from "@/lib/cloudLines";
import type {
  ConnectorDetailResponse,
  AccountSettingsResponse,
  AccountSettingsUpdate,
} from "@/types/connector";

interface ConnectorAIProfileViewProps {
  connector: ConnectorDetailResponse;
  settings: AccountSettingsResponse;
  setSettings: React.Dispatch<
    React.SetStateAction<AccountSettingsResponse | null>
  >;
  savingSection: string | null;
  /**
   * Saves one section; `auto` marks a save on blur or a switch,
   * which the page confirms quietly here rather than by a toast.
   */
  onSave: (
    sectionKey: string,
    update: AccountSettingsUpdate,
    options?: { auto?: boolean },
  ) => Promise<InstructionsSaveResult>;
  readOnly?: boolean;
  /** Offers the 1-credit "Refresh writing profile" (the owner's page; not a read-only view). */
  canRefreshVoice?: boolean;
  /**
   * The avatar + @handle header. The user's account page names the account
   * in its top bar instead and passes `false`; a read-only view keeps it.
   */
  showIdentity?: boolean;
}

export function ConnectorAIProfileView({
  connector,
  settings,
  setSettings,
  savingSection,
  onSave,
  readOnly = false,
  canRefreshVoice = false,
  showIdentity = true,
}: ConnectorAIProfileViewProps) {
  const intl = useIntl();
  const { isReadOnly } = useAccessState();
  const platformName =
    connector.platform === "x"
      ? "X/Twitter"
      : networkName(connector.platform);

  // "About you" and Writer Instructions save on blur and on the Auto-detect
  // switch as well as by Save. The bio is saved as its two
  // columns: no override while Auto-detect is on. Where nothing can be
  // detected (no posts to read, no profile bio: LinkedIn) the bio is the
  // user's own: no switch, saved with Auto-detect off.
  const bioDetectable = settings.voice_buildable !== false || !!(settings.enriched_bio || settings.bio);
  const bioAuto = bioDetectable && settings.bio_auto_enabled;
  const bioValue = {
    bio_auto_enabled: bioAuto,
    bio_override: bioAuto ? null : (settings.bio_override ?? null),
  };
  const bio = useInstructionsAutosave({
    value: bioValue,
    save: (value, auto) => onSave("bio", value, { auto }),
    tooLong: (value) => (value.bio_override ?? "").length > MAX_INSTRUCTIONS_CHARS,
    disabled: readOnly,
  });
  const writerInstructions = settings.writer_instructions ?? "";
  const writer = useInstructionsAutosave({
    value: writerInstructions,
    save: (value, auto) => onSave("writer_instructions", { writer_instructions: value }, { auto }),
    tooLong: (value) => value.length > MAX_INSTRUCTIONS_CHARS,
    disabled: readOnly,
  });

  return (
    <>
      {showIdentity && (
      <div className="flex items-center gap-3 mb-6">
        <PlatformAvatar
          platform={connector.platform}
          avatarUrl={connector.platform_avatar_url}
          username={connector.platform_username}
          displayName={connector.platform_display_name}
          size={48}
        />
        <div>
          <h1 className="font-display text-2xl font-title tracking-[-0.035em] flex items-center gap-2">
            <span className="ltr-run">{accountLabel(connector)}</span>
            <VerifiedBadge type={connector.verified_type} />
          </h1>
          <p className="text-sm text-muted-foreground">
            {intl.formatMessage(
              { id: "connectors.ai_profile.identity_subtitle", defaultMessage: "Channel settings · {platform}" },
              { platform: platformName },
            )}
          </p>
        </div>
      </div>
      )}

      <div className="flex flex-col gap-6 max-w-3xl">
        <PlanNeededNote />
        {readOnly && !isReadOnly && cloudLines.profileReadOnlyUnpaid && (
          <div className="flex items-start gap-2 rounded-lg border border-border bg-muted/40 px-3 py-2 text-sm text-muted-foreground">
            <Lock className="mt-0.5 size-4 shrink-0" />
            <span>{cloudLines.profileReadOnlyUnpaid(intl.formatMessage)}</span>
          </div>
        )}
        <VoiceProfileCard
          connectionId={connector.id}
          settings={settings}
          setSettings={setSettings}
          onSave={(section, update) => onSave(section, update)}
          readOnly={readOnly}
          canRefresh={canRefreshVoice}
        />

        <SettingSection
          title={intl.formatMessage({ id: "connectors.ai_profile.about_title", defaultMessage: "About you" })}
          description={intl.formatMessage({
            id: "connectors.ai_profile.about_description",
            defaultMessage: "Private context for your drafts. Editing this does not change your social profile bio.",
          })}
          autoValue={settings.enriched_bio || settings.bio}
          overrideValue={settings.bio_override}
          autoEnabled={bioAuto}
          autoAvailable={bioDetectable}
          isSaving={savingSection === "bio"}
          onToggleAuto={(enabled, currentAutoValue) => {
            const override =
              !enabled && !settings.bio_override
                ? currentAutoValue
                : settings.bio_override;
            setSettings((prev) =>
              prev
                ? { ...prev, bio_auto_enabled: enabled, bio_override: override }
                : prev,
            );
            void bio.flush(true, {
              bio_auto_enabled: enabled,
              bio_override: enabled ? null : (override ?? null),
            });
          }}
          onOverrideChange={(value) => {
            setSettings((prev) =>
              prev ? { ...prev, bio_override: value } : prev,
            );
          }}
          onOverrideBlur={() => void bio.flush(true)}
          onSave={() => void bio.flush(false)}
          maxLength={MAX_INSTRUCTIONS_CHARS}
          status={<InstructionsSaveStatus state={bio.state} />}
          placeholder={intl.formatMessage({ id: "connectors.ai_profile.about_placeholder", defaultMessage: "Enter bio..." })}
          // A connected TikTok with no bio and no public video has nothing to
          // analyse: said so, never "connect and wait" (TikTok app review r1).
          notDetected={
            sharesPublicOnly(connector.platform)
              ? intl.formatMessage({
                  id: "connectors.ai_profile.not_detected_public_only",
                  defaultMessage:
                    "Not yet detected. It fills in from your TikTok bio and public videos — TikTok shares only public videos.",
                })
              : undefined
          }
          rows={7}
          readOnly={readOnly}
        />

        <Card>
          <CardHeader>
            <div>
              <CardTitle>
                {intl.formatMessage({ id: "connectors.ai_profile.writer_title", defaultMessage: "Writer Instructions" })}
              </CardTitle>
              <CardDescription className="mt-2">
                {intl.formatMessage({
                  id: "connectors.ai_profile.writer_description",
                  defaultMessage: "How posts for this account are written. They add to your Writer Instructions and win where the two disagree.",
                })}
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex justify-end">
              <CopyButton value={settings.writer_instructions || ""} />
            </div>
            <div className="space-y-1.5">
              <Textarea
                value={writerInstructions}
                readOnly={readOnly}
                onBlur={() => void writer.flush(true)}
                maxLength={MAX_INSTRUCTIONS_CHARS}
                onChange={(e) =>
                  setSettings((prev) =>
                    prev
                      ? { ...prev, writer_instructions: e.target.value }
                      : prev,
                  )
                }
                rows={8}
                placeholder={intl.formatMessage({
                  id: "connectors.ai_profile.writer_placeholder",
                  defaultMessage: "e.g. Always include a call to action. Use informal tone for this channel.",
                })}
                className={
                  readOnly ? "cursor-not-allowed bg-background/50" : undefined
                }
              />
              <InstructionsCounter length={writerInstructions.length} />
            </div>
          </CardContent>
          <CardFooter className="gap-3">
            <Button
              onClick={() => void writer.flush(false)}
              disabled={readOnly || savingSection === "writer_instructions"}
              size="sm"
            >
              {savingSection === "writer_instructions" && (
                <Loader2 className="size-4 animate-spin mr-2" />
              )}
              {intl.formatMessage({ id: "connectors.ai_profile.save", defaultMessage: "Save" })}
            </Button>
            <InstructionsSaveStatus state={writer.state} />
          </CardFooter>
        </Card>
      </div>

    </>
  );
}
