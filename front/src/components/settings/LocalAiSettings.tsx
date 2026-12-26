"use client";

import { createElement, useCallback, useEffect, useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { CommandCopy, START_COMMAND } from "@/components/localAi/CommandCopy";
import { SUBSCRIPTIONS_ENV_LINE } from "@/edition/localAi";
import { useAccountChanged } from "@/components/localAi/useAccountChanged";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import { useAuth } from "@/hooks/useAuth";
import { failedActionText } from "@/lib/apiErrorText";
import { updateCreatorSettings } from "@/services/creator-settings";
import { resetAiImageModelsCache } from "@/components/media/useAiImageModels";
import { resetAiVideoModelsCache } from "@/components/media/useAiVideoGeneration";
import { localAiProviders } from "@/lib/localAi";
import { OllamaSettings } from "@/components/settings/OllamaSettings";
import { openSubscriptionLogin, useSubscriptionAccountChanges } from "@/lib/subscriptionLogin";
import { cn } from "@/lib/utils";
import { getSubscriptionAccounts, logOutSubscription, type SubscriptionAccount } from "@/services/localAi";
import { getSubscriptionProviderIcon } from "@/utils/referenceIcons";

/**
 * The accounts of the enabled subscriptions, read again when the choice changes, after a sign-in or logout and on coming
 * back to the tab. With none enabled nothing is asked: opening General never probes the local AI service then.
 */
function useSubscriptionAccounts(enabled: string): SubscriptionAccount[] | null {
  const changes = useSubscriptionAccountChanges();
  const [read, setRead] = useState<{ enabled: string; accounts: SubscriptionAccount[] } | null>(null);
  const [focused, setFocused] = useState(0);
  const refocus = useCallback(() => setFocused((n) => n + 1), []);

  useEffect(() => {
    if (!enabled) return;
    window.addEventListener("focus", refocus);
    return () => window.removeEventListener("focus", refocus);
  }, [enabled, refocus]);

  useEffect(() => {
    if (!enabled) return;
    let live = true;
    // A failed read keeps what is shown; the next one tries again.
    getSubscriptionAccounts().then((accounts) => { if (live) setRead({ enabled, accounts }); }, () => {});
    return () => { live = false; };
  }, [enabled, changes, focused]);

  return enabled && read?.enabled === enabled ? read.accounts : null;
}

/** Each local subscription: what it gives, its switch and, while on, its account: "Connect account", or "Reconnect account" and "Log out". */
export function LocalAiSettings() {
  const intl = useIntl();
  const { user, refreshUser } = useAuth();
  const [saving, setSaving] = useState(false);
  const flags = user?.local_subscriptions;
  // The server's own words are English; one it adds before we have its line here shows them.
  const about: Record<string, string> = {
    claude: intl.formatMessage({ id: "settings.local_ai.about.claude", defaultMessage: "Chat, post writing and web search with Claude Opus, Sonnet and Haiku, through Claude Code. Needs Claude Pro or Max." }),
    codex: intl.formatMessage({ id: "settings.local_ai.about.codex", defaultMessage: "Chat, post writing, web search and ChatGPT Images, through OpenAI Codex. Needs ChatGPT Plus or Pro." }),
    grok: intl.formatMessage({ id: "settings.local_ai.about.grok", defaultMessage: "Chat, post writing, Grok Imagine pictures and video, through Grok Build. No web search. Needs SuperGrok or X Premium+." }),
    gemini: intl.formatMessage({ id: "settings.local_ai.about.gemini", defaultMessage: "Chat, post writing and Nano Banana pictures, through Google Antigravity. No web search. Needs a Google AI plan." }),
    ollama: intl.formatMessage({ id: "settings.local_ai.about.ollama", defaultMessage: "Chat, post writing and editing on the models your own Ollama server runs, on this computer or another one. Text only; the agent needs a model with tools." }),
  };
  const providers = localAiProviders(user);
  // Only a subscription has an account: an Ollama server is set in its own form (`OllamaSettings`).
  const accounts = useSubscriptionAccounts(providers.filter(({ key, transport }) => flags?.[key] === true && transport !== "ollama").map(({ key }) => key).join(","));

  const toggle = async (provider: string, checked: boolean) => {
    setSaving(true);
    try {
      await updateCreatorSettings({ local_subscriptions: { [provider]: checked } });
      resetAiImageModelsCache();
      resetAiVideoModelsCache();
      await refreshUser();
    } catch (error) {
      toast.error(failedActionText(error, intl, intl.formatMessage({ id: "settings.local_ai.save_failed", defaultMessage: "Couldn't save your Local AI settings. Try again." })));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card id="local-ai" data-testid="local-ai-settings">
      <CardHeader>
        <CardTitle>{intl.formatMessage({ id: "settings.local_ai.title", defaultMessage: "Local AI" })}</CardTitle>
        <CardDescription>{intl.formatMessage({ id: "settings.local_ai.description", defaultMessage: "Turn one on to use its models in model menus." })}</CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="divide-y divide-line2">
          {providers.map(({ key, name, description, transport }) => {
            const on = flags?.[key] === true;
            return (
              <li key={key} className="flex gap-3 py-4 first:pt-0 last:pb-0" data-testid={`local-ai-row-${key}`}>
                {createElement(getSubscriptionProviderIcon(key), { className: "mt-0.5 size-5 shrink-0", "aria-hidden": true })}
                <div className="min-w-0 flex-1 space-y-1">
                  <label htmlFor={`local-ai-${key}`} className="block text-sm font-medium">{name}</label>
                  <p id={`local-ai-${key}-about`} className="text-sm text-muted-foreground">{about[key] ?? description}</p>
                  {on && transport === "ollama" && <OllamaSettings />}
                  {on && transport !== "ollama" && accounts && <AccountLine provider={key} name={name} account={accounts.find((a) => a.key === key)} />}
                </div>
                <Switch id={`local-ai-${key}`} checked={on} disabled={saving}
                  onCheckedChange={(checked) => { void toggle(key, checked); }} aria-label={name} aria-describedby={`local-ai-${key}-about`} />
              </li>
            );
          })}
        </ul>
        {/* The subscriptions' bridge is off on this server: what turns it on (local_ai/README.md). */}
        {SUBSCRIPTIONS_ENV_LINE && !providers.some(({ transport }) => transport !== "ollama") && (
          <div className="mt-4 space-y-1.5 border-t border-line2 pt-4" data-testid="local-ai-bridge-off">
            <p className="text-sm font-medium">
              {intl.formatMessage({ id: "settings.local_ai.bridge_off.title", defaultMessage: "Claude, ChatGPT (Codex), Grok and Gemini (Antigravity) subscriptions" })}
            </p>
            <p className="text-sm text-muted-foreground">
              {intl.formatMessage(
                { id: "settings.local_ai.bridge_off.line", defaultMessage: "Add {line} to the .env file on your server, then run:" },
                { line: SUBSCRIPTIONS_ENV_LINE },
              )}
            </p>
            <CommandCopy command={START_COMMAND} />
          </div>
        )}
        {accounts?.some((account) => account.state === "unavailable") && (
          <div className="mt-4 space-y-1.5">
            <p className="text-sm text-wait-text">{intl.formatMessage({ id: "model_sections.unavailable", defaultMessage: "Local AI isn't running. Run in the project folder:" })}</p>
            <CommandCopy command={START_COMMAND} />
          </div>
        )}
      </CardContent>
    </Card>
  );
}

/** An enabled subscription's state, whose account it is, and the buttons that connect, change or log it out. */
function AccountLine({ provider, name, account }: { provider: string; name: string; account: SubscriptionAccount | undefined }) {
  const intl = useIntl();
  if (!account) return null;
  const { state } = account;
  const when = account.resets_at
    ? intl.formatDate(account.resets_at, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
    : null;
  const line = state === "ready"
    ? intl.formatMessage({ id: "settings.local_ai.connected", defaultMessage: "Logged in" })
    : state === "logged_out"
      ? intl.formatMessage({ id: "model_sections.logged_out", defaultMessage: "Not logged in." })
      : state === "limited"
        ? when
          ? intl.formatMessage({ id: "model_sections.limited_until", defaultMessage: "Usage limit reached. Resets {when}." }, { when })
          : intl.formatMessage({ id: "model_sections.limited", defaultMessage: "Usage limit reached. Try again later." })
        : intl.formatMessage({ id: "model_sections.unavailable_again", defaultMessage: "Local AI isn't running." });
  const who = [account.email, account.plan && intl.formatMessage(
    { id: "settings.local_ai.plan", defaultMessage: "{plan} plan" },
    { plan: account.plan.charAt(0).toUpperCase() + account.plan.slice(1) },
  )].filter(Boolean).join(" · ");
  const action = state === "logged_out"
    ? intl.formatMessage({ id: "model_sections.connect_account", defaultMessage: "Connect account" })
    : intl.formatMessage({ id: "settings.local_ai.reconnect", defaultMessage: "Reconnect account" });
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 pt-1">
      <p className="flex min-w-0 items-start gap-2 text-sm">
        <span aria-hidden className={cn("mt-1.5 size-2 shrink-0 rounded-full", state === "ready" ? "bg-run" : "bg-wait")} />
        <span className="min-w-0 break-words">
          <span className={state === "ready" ? undefined : "text-wait-text"}>{line}</span>
          {who && state !== "logged_out" && <span className="text-muted-foreground"> · {who}</span>}
        </span>
      </p>
      {state !== "unavailable" && (
        <div className="flex flex-wrap items-center gap-1">
          <Button variant={state === "logged_out" ? "default" : "outline"} size="sm" onClick={() => openSubscriptionLogin(provider)}
            aria-label={`${action}: ${name}`}>
            {action}
          </Button>
          {state !== "logged_out" && <LogOutButton provider={provider} name={name} />}
        </div>
      )}
    </div>
  );
}

/** Asked first: the login is the whole install's, and getting it back takes the sign-in again. */
function LogOutButton({ provider, name }: { provider: string; name: string }) {
  const intl = useIntl();
  const accountChanged = useAccountChanged();
  const [pending, setPending] = useState(false);
  const label = intl.formatMessage({ id: "settings.local_ai.log_out", defaultMessage: "Log out" });
  const failed = intl.formatMessage({ id: "settings.local_ai.log_out_failed", defaultMessage: "Couldn't log out. Try again." });

  const logOut = async () => {
    setPending(true);
    try {
      if ((await logOutSubscription(provider)).state !== "idle") toast.error(failed);
    } catch (error) {
      toast.error(failedActionText(error, intl, failed));
    } finally {
      setPending(false);
      accountChanged();
    }
  };

  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button variant="ghost" size="sm" disabled={pending} aria-label={`${label}: ${name}`}>
          {pending ? intl.formatMessage({ id: "settings.local_ai.logging_out", defaultMessage: "Logging out…" }) : label}
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            {intl.formatMessage({ id: "settings.local_ai.log_out_title", defaultMessage: "Log out of {name}?" }, { name })}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {intl.formatMessage({ id: "settings.local_ai.log_out_about", defaultMessage: "{name} models stop working until you connect an account again." }, { name })}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>{intl.formatMessage({ id: "settings.local_ai.cancel", defaultMessage: "Cancel" })}</AlertDialogCancel>
          <AlertDialogAction onClick={() => { void logOut(); }}>{label}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
