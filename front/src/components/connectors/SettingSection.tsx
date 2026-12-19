"use client";

import { useState, type ReactNode } from "react";
import { Check, Copy, Loader2 } from "lucide-react";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { InstructionsCounter } from "@/components/settings/InstructionsSaveStatus";

export function CopyButton({ value }: { value: string }) {
  const intl = useIntl();
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    if (!value) return;
    await navigator.clipboard.writeText(value);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <Button
      variant="ghost"
      size="icon"
      className="size-8"
      aria-label={
        copied
          ? intl.formatMessage({ id: "connectors.setting_section.copied", defaultMessage: "Copied" })
          : intl.formatMessage({ id: "connectors.setting_section.copy", defaultMessage: "Copy text" })
      }
      onClick={handleCopy}
      disabled={!value}
    >
      {copied ? (
        <Check className="size-4 text-run-text" />
      ) : (
        <Copy className="size-4" />
      )}
    </Button>
  );
}

interface SettingSectionProps {
  title: string;
  description: string;
  autoValue: string | null;
  overrideValue: string | null;
  autoEnabled: boolean;
  isSaving: boolean;
  onToggleAuto: (enabled: boolean, autoValue: string | null) => void;
  onOverrideChange: (value: string) => void;
  /** The override textarea lost focus (the view saves it then). */
  onOverrideBlur?: () => void;
  onSave: () => void;
  /** The override's cap: the textarea stops there and a counter shows near it. */
  maxLength?: number;
  /** Beside Save: the quiet state of the last save. */
  status?: ReactNode;
  placeholder: string;
  rows?: number;
  readOnly?: boolean;
  /**
   * Slot on the header row, right-aligned against the title — for a control
   * that regenerates the field rather than edits it (the voice refresh on
   * "About you"). Kept as a slot so this shared component stays ignorant of
   * what a given field costs to rebuild.
   */
  action?: ReactNode;
  /** The auto field's line while nothing is detected; the default asks to wait for analysis. */
  notDetected?: string;
  /**
   * False where nothing can be detected (a network Postory reads nothing from,
   * LinkedIn): no Auto-detect switch, the field is the user's to write.
   */
  autoAvailable?: boolean;
}

/**
 * An auto-detected field with a manual override — the shape every per-account
 * AI setting takes (`<field>` / `<field>_override` / `<field>_auto_enabled`).
 *
 * Shared by the account settings page and the X post-signup wizard: both edit
 * the same columns through the same endpoint, so the toggle semantics must not
 * be re-implemented per surface.
 */
export function SettingSection({
  title,
  description,
  autoValue,
  overrideValue,
  autoEnabled: autoOn,
  isSaving,
  onToggleAuto,
  onOverrideChange,
  onOverrideBlur,
  onSave,
  maxLength,
  status,
  placeholder,
  rows = 4,
  readOnly = false,
  action,
  notDetected,
  autoAvailable = true,
}: SettingSectionProps) {
  const intl = useIntl();
  const autoEnabled = autoAvailable && autoOn;
  const displayValue = autoEnabled ? autoValue || "" : overrideValue || "";

  return (
    <Card>
      <CardHeader>
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <CardTitle>{title}</CardTitle>
            <CardDescription className="mt-2">
              {description}
              {autoAvailable && " "}
              {autoAvailable &&
                (autoEnabled
                  ? intl.formatMessage({ id: "connectors.setting_section.auto_on_hint", defaultMessage: "Disable Auto-detect to edit manually." })
                  : intl.formatMessage({ id: "connectors.setting_section.auto_off_hint", defaultMessage: "Enable Auto-detect to generate it automatically." }))}
            </CardDescription>
          </div>
          {action && <div className="shrink-0">{action}</div>}
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className={autoAvailable ? "flex items-center justify-between" : "flex justify-end"}>
          {autoAvailable && (
            <div className="flex items-center gap-3">
              {/* transparent ::before enlarges the 20px-tall tap target without affecting layout */}
              <Switch
                id={`auto-${title}`}
                className="relative before:absolute before:-inset-x-1 before:top-1/2 before:h-11 before:-translate-y-1/2 before:content-['']"
                checked={autoEnabled}
                disabled={readOnly}
                onCheckedChange={(enabled) => onToggleAuto(enabled, autoValue)}
              />
              <Label htmlFor={`auto-${title}`} className="text-sm cursor-pointer">
                {intl.formatMessage({ id: "connectors.setting_section.auto_detect", defaultMessage: "Auto-detect" })}
              </Label>
            </div>
          )}
          <CopyButton value={displayValue} />
        </div>
        {autoEnabled ? (
          <Textarea
            value={autoValue || ""}
            readOnly
            rows={rows}
            className="cursor-not-allowed bg-background/50"
            placeholder={
              notDetected ??
              intl.formatMessage({
                id: "connectors.setting_section.not_detected",
                defaultMessage: "Not yet detected. Connect your channel and wait for analysis to complete.",
              })
            }
          />
        ) : (
          <div className="space-y-1.5">
            <Textarea
              value={overrideValue || ""}
              onChange={(e) => onOverrideChange(e.target.value)}
              onBlur={onOverrideBlur}
              readOnly={readOnly}
              maxLength={maxLength}
              rows={rows}
              className={
                readOnly ? "cursor-not-allowed bg-background/50" : undefined
              }
              placeholder={placeholder}
            />
            {maxLength !== undefined && (
              <InstructionsCounter length={(overrideValue || "").length} />
            )}
          </div>
        )}
      </CardContent>
      <CardFooter className="gap-3">
        <Button
          onClick={onSave}
          disabled={readOnly || isSaving || autoEnabled}
          size="sm"
        >
          {isSaving && <Loader2 className="size-4 animate-spin mr-2" />}
          {intl.formatMessage({ id: "connectors.setting_section.save", defaultMessage: "Save" })}
        </Button>
        {status}
      </CardFooter>
    </Card>
  );
}
