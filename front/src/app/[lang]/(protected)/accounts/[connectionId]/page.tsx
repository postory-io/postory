"use client";

import { useState, useEffect, useCallback } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { useIntl } from "react-intl";
import { AccountPageNav } from "@/components/connectors/AccountPageNav";
import { AccountTopBar } from "@/components/connectors/AccountTopBar";
import { AccountSlotsEditor } from "@/components/connectors/AccountSlotsEditor";
import { PageBody } from "@/components/layout/PageBody";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";
import { useAccessState } from "@/hooks/useAccessState";
import { Button } from "@/components/ui/button";
import { AccountIdentity } from "@/components/ui/platform-avatar";
import { ConnectorAIProfileView } from "@/components/connectors/ConnectorAIProfileView";
import { ensureNetworksLoaded, useNetworks } from "@/contexts/NetworksContext";
import { hasAccountData } from "@/lib/accountDataPlatforms";
import { ApiError } from "@/services/api";
import { mergeSavedSettings } from "@/components/connectors/mergeSavedSettings";
import {
  isTooLongRefusal,
  type InstructionsSaveResult,
} from "@/components/settings/useInstructionsAutosave";
import {
  getConnectorDetail,
  listConnectors,
  getAccountSettings,
  updateAccountSettings,
} from "@/services/connectors";
import type {
  ConnectorDetailResponse,
  ConnectorResponse,
  AccountSettingsResponse,
  AccountSettingsUpdate,
} from "@/types/connector";

export default function AccountSettingsPage() {
  const intl = useIntl();
  const params = useParams<{ connectionId: string }>();
  const { isReadOnly } = useAccessState();
  const [listConnection, setListConnection] =
    useState<ConnectorResponse | null>(null);
  const [connector, setConnector] = useState<ConnectorDetailResponse | null>(
    null,
  );
  const [settings, setSettings] = useState<AccountSettingsResponse | null>(
    null,
  );
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<"not_found" | "failed" | null>(null);
  const [savingSection, setSavingSection] = useState<string | null>(null);
  // A network with an archive (the catalog's `archive` capability) has the Data page.
  useNetworks();
  const hasData = hasAccountData(connector?.platform);

  // Every state write sits in a promise callback, never in the effect's own
  // body (`react-hooks/set-state-in-effect`).
  const loadData = useCallback(
    () =>
      Promise.all([
        getConnectorDetail(params.connectionId),
        getAccountSettings(params.connectionId),
        listConnectors(),
        ensureNetworksLoaded().catch(() => undefined),
      ])
        .then(([connectorData, settingsData, accountList]) => {
          setConnector(connectorData);
          setListConnection(
            accountList.connectors.find(
              (item) => item.id === params.connectionId,
            ) ?? null,
          );
          setSettings(settingsData);
        })
        .catch((err) => {
          // A 404 here is expected business logic: the connection was deleted or
          // the URL (stale bookmark / shared link) doesn't belong to this user.
          // The UI already shows a friendly "not found" state, so don't log it as
          // a console error — that would report it to product analytics as a false exception.
          // A 422 is the same for the reader: the id in the URL is not an id at all.
          if (err instanceof ApiError && (err.status === 404 || err.status === 422)) {
            setError("not_found");
          } else {
            console.error("Failed to load account settings:", err);
            setError("failed");
          }
        })
        .finally(() => setIsLoading(false)),
    [params.connectionId],
  );

  useEffect(() => {
    void loadData();
  }, [loadData]);

  // The composer's "Edit slots" opens #posting-slots; the section exists only
  // once the page has loaded, after the browser's own hash scroll, and the
  // cards above it still grow for a moment: it is brought up again then,
  // unless the user has started scrolling.
  const slotsReady = !isLoading && !!connector;
  useEffect(() => {
    if (!slotsReady || window.location.hash !== "#posting-slots") return;
    const show = () => document.getElementById("posting-slots")?.scrollIntoView({ block: "start" });
    show();
    const timers = [300, 900].map((ms) => window.setTimeout(show, ms));
    const stop = () => timers.forEach((timer) => window.clearTimeout(timer));
    const events = ["wheel", "touchstart", "keydown"] as const;
    events.forEach((name) => window.addEventListener(name, stop, { once: true }));
    return () => {
      stop();
      events.forEach((name) => window.removeEventListener(name, stop));
    };
  }, [slotsReady]);

  // `auto` is a save on blur or a switch: the view shows its
  // quiet state, so only a failure toasts — it may land after the user left.
  const handleSave = async (
    sectionKey: string,
    update: AccountSettingsUpdate,
    options?: { auto?: boolean },
  ): Promise<InstructionsSaveResult> => {
    const auto = options?.auto ?? false;
    if (!auto) setSavingSection(sectionKey);
    try {
      const updated = await updateAccountSettings(params.connectionId, update);
      setSettings((prev) => (prev ? mergeSavedSettings(prev, update, updated) : updated));
      if (!auto) {
        toast.success(
          intl.formatMessage({ id: "connectors.account_page.saved", defaultMessage: "Settings saved" }),
        );
      }
      return "saved";
    } catch (err) {
      if (isTooLongRefusal(err)) return "too_long";
      console.error("Failed to save settings:", err);
      toast.error(
        intl.formatMessage({ id: "connectors.account_page.save_failed", defaultMessage: "Failed to save settings" }),
      );
      return "failed";
    } finally {
      if (!auto) setSavingSection(null);
    }
  };

  if (isLoading) {
    return (
      <PageBody width="narrow" align="start">
        <AccountTopBar />
        <div className="flex items-center justify-center py-24">
          <Loader2 className="size-6 animate-spin text-muted-foreground" />
        </div>
      </PageBody>
    );
  }

  if (error || !connector || !settings) {
    return (
      <PageBody width="narrow" align="start">
        <AccountTopBar />
        <div className="text-center py-24 space-y-4">
          <p className="text-muted-foreground">
            {error === "failed"
              ? intl.formatMessage({
                  id: "connectors.account_page.load_failed",
                  defaultMessage: "Failed to load channel settings. Please try again.",
                })
              : intl.formatMessage({ id: "connectors.data.account_not_found", defaultMessage: "Channel not found." })}
          </p>
          <Button variant="outline" asChild>
            <Link href="/settings/channels">
              {intl.formatMessage({ id: "connectors.data.back_to_accounts", defaultMessage: "Back to Channels" })}
            </Link>
          </Button>
        </div>
      </PageBody>
    );
  }

  const hasNav = hasData;
  return (
    // Tabs sit right under the bar; with none, the cards take their 16px.
    <PageBody width="narrow" align="start" className={hasNav ? undefined : "pt-4"}>
      <AccountTopBar account={connector} />
      {hasNav && (
        <AccountPageNav connectionId={params.connectionId} active="profile" />
      )}
      {/* On a phone the bar cuts a long name: the page says it whole. */}
      <AccountIdentity
        platform={connector.platform}
        avatarUrl={connector.platform_avatar_url}
        username={connector.platform_username}
        displayName={connector.platform_display_name}
        verifiedType={connector.verified_type}
        size={24}
        containerClassName="mb-4 sm:hidden"
        labelClassName="whitespace-normal [&>[data-slot=account-handle]]:whitespace-normal [overflow-wrap:anywhere]"
      />
      <div id="posting-slots" className="mb-6 max-w-3xl scroll-mt-4">
        <AccountSlotsEditor
          connectionId={params.connectionId}
          readOnly={
            isReadOnly ||
            !listConnection ||
            !!listConnection.suspended ||
            !!listConnection.is_plan_paused
          }
        />
      </div>
      <ConnectorAIProfileView
        connector={connector}
        settings={settings}
        setSettings={setSettings}
        savingSection={savingSection}
        onSave={handleSave}
        readOnly={
          isReadOnly ||
          !listConnection ||
          !!listConnection.suspended ||
          !!listConnection.is_plan_paused
        }
        canRefreshVoice
        showIdentity={false}
      />

    </PageBody>
  );
}
