"use client";

import { useState, useEffect, useCallback } from "react";
import { Loader2 } from "lucide-react";
import { FormattedMessage, useIntl } from "react-intl";
import { toast } from "sonner";

import { failedActionText } from "@/lib/apiErrorText";
import {
  getNotificationPreferences,
  updateNotificationPreferences,
} from "@/services/notification-preferences";
import type { NotificationPreferences } from "@/types/notification-preferences";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { LETTERS_AFTER_ALERTS, LETTERS_BEFORE_ALERTS, type LetterPref } from "@/components/settings/letterPrefs";
import { TelegramChannelCard } from "@/components/settings/TelegramChannelCard";

export function NotificationsSettings() {
  const intl = useIntl();
  const [preferences, setPreferences] = useState<NotificationPreferences | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [savingField, setSavingField] = useState<string | null>(null);

  const loadPreferences = useCallback(async () => {
    try {
      const data = await getNotificationPreferences();
      setPreferences(data);
    } catch (error) {
      toast.error(
        failedActionText(
          error,
          intl,
          intl.formatMessage({
            id: "settings.notifications.load_failed",
            defaultMessage: "Couldn't load your notification settings. Try again.",
          }),
        ),
      );
    } finally {
      setIsLoading(false);
    }
  }, [intl]);

  useEffect(() => {
    loadPreferences();
  }, [loadPreferences]);

  const handleToggle = async (field: keyof NotificationPreferences, checked: boolean) => {
    if (!preferences) return;

    const prev = preferences;
    setPreferences({ ...preferences, [field]: checked });
    setSavingField(field);

    try {
      const updated = await updateNotificationPreferences({ [field]: checked });
      setPreferences(updated);
    } catch (error) {
      setPreferences(prev);
      toast.error(failedActionText(error, intl, intl.formatMessage({ id: "settings.notifications.update_failed", defaultMessage: "Failed to update preference." })));
    } finally {
      setSavingField(null);
    }
  };

  if (isLoading) {
    return (
      <div className="flex justify-center py-8">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (!preferences) {
    const retry = () => {
      setIsLoading(true);
      void loadPreferences();
    };
    return (
      <div role="alert" className="flex items-center justify-between gap-4 rounded-2xl border border-destructive/30 p-4 text-sm">
        <span>{intl.formatMessage({ id: "settings.notifications.load_failed", defaultMessage: "Couldn't load your notification settings. Try again." })}</span>
        <Button variant="outline" onClick={retry}>
          {intl.formatMessage({ id: "mcp.manage.retry", defaultMessage: "Retry" })}
        </Button>
      </div>
    );
  }

  // A letter's switch, as the alerts' own below.
  const letterRow = ({ field, title, description }: LetterPref) => (
    <div key={field} className="flex items-center justify-between gap-3 py-2">
      <div className="min-w-0">
        <div className="text-sm font-medium">
          <FormattedMessage id={title.id} defaultMessage={title.defaultMessage} />
        </div>
        <div className="text-xs text-muted-foreground">
          <FormattedMessage id={description.id} defaultMessage={description.defaultMessage} />
        </div>
      </div>
      <Switch
        checked={preferences[field]}
        onCheckedChange={(checked) => handleToggle(field, checked)}
        disabled={savingField === field}
        aria-label={intl.formatMessage(title)}
        data-testid={`pref-${field}`}
      />
    </div>
  );

  return (
    <div className="flex flex-col gap-6">
      {preferences.mail_available !== false && (
        <Card>
          <CardHeader>
            <CardTitle>
              <FormattedMessage id="settings.notifications.email_title" defaultMessage="Email Notifications" />
            </CardTitle>
            <CardDescription>
              <FormattedMessage id="settings.notifications.email_description" defaultMessage="Choose which emails you receive from Postory." />
            </CardDescription>
          </CardHeader>
          <CardContent>
            {LETTERS_BEFORE_ALERTS.map(letterRow)}
            <div className="flex items-center justify-between gap-3 py-2">
              <div className="min-w-0">
                <div className="text-sm font-medium">
                  <FormattedMessage id="settings.notifications.alerts_title" defaultMessage="Account & problem alerts" />
                </div>
                <div className="text-xs text-muted-foreground">
                  <FormattedMessage id="settings.notifications.alerts_description" defaultMessage="Account warnings and service failures" />
                </div>
              </div>
              <Switch
                checked={preferences.product_alerts_enabled}
                onCheckedChange={(checked) => handleToggle("product_alerts_enabled", checked)}
                disabled={savingField === "product_alerts_enabled"}
                aria-label={intl.formatMessage({ id: "settings.notifications.alerts_title", defaultMessage: "Account & problem alerts" })}
                data-testid="pref-product_alerts_enabled"
              />
            </div>
            {LETTERS_AFTER_ALERTS.map(letterRow)}
          </CardContent>
        </Card>
      )}

      <TelegramChannelCard
        telegramEnabled={preferences.telegram_enabled}
        onToggleTelegram={(checked) => handleToggle("telegram_enabled", checked)}
        toggleSaving={savingField === "telegram_enabled"}
      />
    </div>
  );
}
