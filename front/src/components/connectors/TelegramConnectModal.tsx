"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useIntl, type MessageDescriptor } from "react-intl";
import { Copy, ExternalLink, Loader2, Megaphone, Users } from "lucide-react";
import analytics from "@/lib/analytics";
import { toast } from "sonner";

import { useNextStep } from "@/components/billing/plans/useNextStep";
import type { ReconnectedChannel } from "@/components/connectors/PlatformConnectModal";
import { reconnectLine, reconnectTitle } from "@/components/connectors/reconnectText";
import { StepTick } from "@/components/onboarding/OnboardingItemRow";
import "@/components/onboarding/setup.css";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { PlatformBadge } from "@/components/ui/platform-badge";
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal";
import { cn } from "@/lib/utils";
import { ApiError } from "@/services/api";
import {
  confirmTelegramConnect,
  readTelegramConnect,
  startTelegramConnect,
  type TelegramChatKind,
  type TelegramConnectStart,
  type TelegramConnectStatus,
} from "@/services/telegramChannels";
import type { ConnectorResponse } from "@/types/connector";
import { CLOUD_TELEGRAM_FAILURES } from "@/lib/cloudLines";

const POLL_MS = 2500;
const ROW_BUTTON = "h-11 sm:h-10";

/** The refusals the bot's webhook ends a connect with (`telegram_channels/connect.py`). */
const FAILURES: Record<string, MessageDescriptor> = {
  ...CLOUD_TELEGRAM_FAILURES,
  bot_cannot_post: {
    id: "connectors.telegram.fail.bot_cannot_post",
    defaultMessage: "The bot can't post there. Add it as an admin allowed to post messages, then try again.",
  },
  not_chat_admin: {
    id: "connectors.telegram.fail.not_chat_admin",
    defaultMessage: "Only an admin of the chat can connect it.",
  },
  account_taken: {
    id: "connectors.telegram.fail.account_taken",
    defaultMessage: "This chat is already connected to another Postory account.",
  },
  bot_not_started: {
    id: "connectors.telegram.fail.bot_not_started",
    defaultMessage: "Open Postory's bot and tap Start first, then try again.",
  },
  confirm_failed: {
    id: "connectors.telegram.fail.confirm_failed",
    defaultMessage: "Too many wrong codes. Start again.",
  },
};
const FAILED: MessageDescriptor = {
  id: "connectors.telegram.fail.generic",
  defaultMessage: "Telegram couldn't be connected. Try again.",
};
const EXPIRED: MessageDescriptor = {
  id: "connectors.telegram.fail.expired",
  defaultMessage: "This link expired. Start again.",
};

interface Attempt {
  key: string;
  start: TelegramConnectStart | null;
  failure: MessageDescriptor | null;
  /** The server's code for the failure (`account_limit`…), when it gave one. */
  failureCode?: string | null;
  started: boolean;
  /** Telegram's checks passed: the chat waits for the code the bot sent whoever added it. */
  held?: Pick<TelegramConnectStatus, "chat" | "added_by"> | null;
}

interface TelegramConnectModalProps {
  /** Mounted while open (`PlatformConnectModal`): each open asks for a fresh token. */
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConnected?: (connection: ConnectorResponse) => void;
  entryPoint?: string;
  /** The channel being reconnected, named in the title. */
  reconnecting?: ReconnectedChannel | null;
}

/**
 * Connect a Telegram channel or group: pick which, follow the
 * deep links that add Postory's bot to it as an admin, and the drawer polls the
 * connect. Once Telegram's checks pass it names the chat and who added the bot,
 * and the code the bot sent that person connects it — a link handed to someone
 * else's chat never connects it to this account on Telegram's side alone.
 */
export function TelegramConnectModal({ open, onOpenChange, onConnected, entryPoint, reconnecting }: TelegramConnectModalProps) {
  const intl = useIntl();
  const [kind, setKind] = useState<TelegramChatKind>("channel");
  const [attempt, setAttempt] = useState(0);
  // One record per token asked for (`key`: its kind and retry), so a late answer
  // for an earlier kind never shows; none yet for this key: still loading.
  const [record, setRecord] = useState<Attempt | null>(null);
  const key = `${kind}:${attempt}`;
  const current = record?.key === key ? record : null;
  const start = current?.start ?? null;
  const failure = current?.failure ?? null;
  // At the channel limit on the free trial, the way past it is to start the plan, offered where it was met.
  const next = useNextStep({ enabled: open });
  const started = current?.started ?? false;
  const held = current?.held ?? null;
  // Settled: connected or failed — the poll stops and late answers are dropped.
  const settledRef = useRef(false);
  const [code, setCode] = useState("");
  const [codeError, setCodeError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);

  // A fresh token whenever the kind changes or the user retries.
  useEffect(() => {
    let alive = true;
    settledRef.current = false;
    startTelegramConnect(kind, entryPoint)
      .then((next) => {
        if (!alive) return;
        setRecord({ key, start: next, failure: null, started: false });
        analytics.capture("oauth_connect_started", { platform: "telegram", entry_point: entryPoint, chat_kind: kind });
      })
      .catch((err: unknown) => {
        if (!alive) return;
        const failed =
          err instanceof ApiError && err.code === "telegram_not_configured"
            ? { id: "connectors.connect.not_configured", defaultMessage: "Connecting this network is not set up yet." }
            : FAILED;
        setRecord({ key, start: null, failure: failed, started: false });
      });
    return () => {
      alive = false;
    };
  }, [key, kind, entryPoint]);

  const finish = useCallback(
    (connection: ConnectorResponse) => {
      analytics.capture("oauth_connect_completed", { platform: "telegram", entry_point: entryPoint, chat_kind: kind });
      toast.success(
        intl.formatMessage(
          { id: "connectors.telegram.connected", defaultMessage: "{name} connected" },
          { name: connection.platform_display_name || connection.platform_username || "Telegram" },
        ),
      );
      onOpenChange(false);
      onConnected?.(connection);
    },
    [entryPoint, intl, kind, onConnected, onOpenChange],
  );

  useEffect(() => {
    if (!start) return;
    let alive = true;
    const update = (patch: Partial<Attempt>) =>
      setRecord((prev) => (prev && prev.key === key ? { ...prev, ...patch } : prev));
    const poll = async () => {
      if (!alive || settledRef.current) return;
      try {
        const status = await readTelegramConnect(start.token);
        if (!alive || settledRef.current) return;
        if (status.state === "started") update({ started: true });
        if (status.state === "confirm") update({ started: true, held: { chat: status.chat, added_by: status.added_by } });
        if (status.state === "connected" && status.connection) {
          settledRef.current = true;
          finish(status.connection);
        } else if (status.state === "failed") {
          settledRef.current = true;
          analytics.capture("oauth_connect_failed", { platform: "telegram", entry_point: entryPoint, reason: status.code });
          update({ failure: (status.code && FAILURES[status.code]) || FAILED, failureCode: status.code ?? null });
        }
      } catch (err) {
        if (!alive) return;
        if (err instanceof ApiError && err.status === 404) {
          settledRef.current = true;
          update({ failure: EXPIRED });
        }
      }
    };
    const timer = setInterval(() => void poll(), POLL_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [key, start, finish, entryPoint]);

  const settle = useCallback(
    (status: TelegramConnectStatus) => {
      if (status.state === "connected" && status.connection) {
        settledRef.current = true;
        finish(status.connection);
      } else if (status.state === "failed") {
        settledRef.current = true;
        analytics.capture("oauth_connect_failed", { platform: "telegram", entry_point: entryPoint, reason: status.code });
        setRecord((prev) =>
          prev && prev.key === key
            ? { ...prev, failure: (status.code && FAILURES[status.code]) || FAILED, failureCode: status.code ?? null }
            : prev,
        );
      }
    },
    [entryPoint, finish, key],
  );

  const confirm = async () => {
    if (!start || confirming || !code.trim()) return;
    setConfirming(true);
    setCodeError(null);
    try {
      settle(await confirmTelegramConnect(start.token, code.trim()));
    } catch (err) {
      if (err instanceof ApiError && err.code === "telegram_code_wrong") {
        setCodeError(intl.formatMessage({
          id: "connectors.telegram.confirm.wrong",
          defaultMessage: "That code is not right. Check the bot's message in Telegram.",
        }));
      } else if (err instanceof ApiError && err.status === 404) {
        settledRef.current = true;
        setRecord((prev) => (prev && prev.key === key ? { ...prev, failure: EXPIRED } : prev));
      } else {
        setCodeError(intl.formatMessage(FAILED));
      }
    } finally {
      setConfirming(false);
    }
  };

  const kinds: { value: TelegramChatKind; label: string; icon: typeof Megaphone }[] = [
    { value: "channel", label: intl.formatMessage({ id: "connectors.telegram.kind.channel", defaultMessage: "Channel" }), icon: Megaphone },
    { value: "group", label: intl.formatMessage({ id: "connectors.telegram.kind.group", defaultMessage: "Group" }), icon: Users },
  ];

  const linkButton = (href: string | undefined, label: string, testId: string, primary: boolean) => (
    <Button
      asChild={Boolean(href)}
      variant={primary ? "default" : "outline"}
      className={cn(ROW_BUTTON, "self-start")}
      disabled={!href}
      data-testid={testId}
    >
      {href ? (
        <a href={href} target="_blank" rel="noopener noreferrer">
          <ExternalLink className="mr-1.5 size-4" />
          {label}
        </a>
      ) : (
        <span className="max-lg:inline-flex max-lg:items-center">
          <Loader2 className="mr-1.5 size-4 animate-spin" />
          {label}
        </span>
      )}
    </Button>
  );

  // Telegram's group picker does not always post the bot's /start: the user sends it.
  const groupCommand = start ? `/start@${start.bot_username} ${start.token}` : null;
  const steps =
    kind === "channel"
      ? [
          {
            done: started,
            text: intl.formatMessage({
              id: "connectors.telegram.step.start",
              defaultMessage: "Open Postory's bot and tap Start.",
            }),
            action: linkButton(start?.start_link, intl.formatMessage({ id: "connectors.telegram.open_bot", defaultMessage: "Open the bot" }), "telegram-open-bot", !started),
          },
          {
            done: false,
            text: intl.formatMessage({
              id: "connectors.telegram.step.add_channel",
              defaultMessage: "Pick your channel and keep the bot's right to post.",
            }),
            action: linkButton(start?.add_link, intl.formatMessage({ id: "connectors.telegram.add_channel", defaultMessage: "Add to a channel" }), "telegram-add-chat", started),
          },
        ]
      : [
          {
            done: started,
            text: intl.formatMessage({
              id: "connectors.telegram.step.start",
              defaultMessage: "Open Postory's bot and tap Start.",
            }),
            action: linkButton(start?.start_link, intl.formatMessage({ id: "connectors.telegram.open_bot", defaultMessage: "Open the bot" }), "telegram-open-bot", !started),
          },
          {
            done: false,
            text: intl.formatMessage({
              id: "connectors.telegram.step.add_group",
              defaultMessage: "Pick your group and add the bot as an admin.",
            }),
            action: linkButton(start?.add_link, intl.formatMessage({ id: "connectors.telegram.add_group", defaultMessage: "Add to a group" }), "telegram-add-chat", started),
          },
          {
            done: false,
            text: intl.formatMessage({
              id: "connectors.telegram.step.group_command",
              defaultMessage: "Then send this message in the group:",
            }),
            action: groupCommand ? (
              <div className="flex min-w-0 items-center gap-2">
                <code
                  data-testid="telegram-group-command"
                  className="ph-no-capture min-w-0 flex-1 break-all rounded-md border border-line2 bg-muted/40 px-2.5 py-2 font-mono text-xs"
                >
                  {groupCommand}
                </code>
                <Button
                  variant="outline"
                  className={ROW_BUTTON}
                  data-testid="telegram-copy-command"
                  onClick={() => {
                    void navigator.clipboard.writeText(groupCommand).then(
                      () => toast.success(intl.formatMessage({ id: "connectors.telegram.command_copied", defaultMessage: "Copied" })),
                      () => undefined,
                    );
                  }}
                >
                  <Copy className="mr-1.5 size-4" />
                  {intl.formatMessage({ id: "connectors.telegram.copy_command", defaultMessage: "Copy" })}
                </Button>
              </div>
            ) : null,
          },
        ];

  return (
    <ResponsiveModal open={open} onOpenChange={onOpenChange}>
      <ResponsiveModalContent data-testid="platform-connect-modal" data-platform="telegram">
        <ResponsiveModalHeader>
          <ResponsiveModalTitle>
            <span className="inline-flex items-center gap-2">
              <PlatformBadge platform="telegram" size={24} />
              {reconnecting
                ? reconnectTitle(intl, reconnecting)
                : intl.formatMessage({ id: "connectors.drawer.telegram.title", defaultMessage: "Connect Telegram" })}
            </span>
          </ResponsiveModalTitle>
          <ResponsiveModalDescription className="text-sm text-muted-foreground">
            {reconnecting
              ? reconnectLine(intl, reconnecting)
              : intl.formatMessage({
                  id: "connectors.drawer.telegram.description",
                  defaultMessage: "Post to your Telegram channel or group through Postory's bot.",
                })}
          </ResponsiveModalDescription>
        </ResponsiveModalHeader>

        <div className="mt-4 flex min-w-0 flex-col gap-5">
          <div
            role="radiogroup"
            aria-label={intl.formatMessage({ id: "connectors.telegram.kind.label", defaultMessage: "What to connect" })}
            className="grid grid-cols-2 gap-2"
          >
            {kinds.map(({ value, label, icon: Icon }) => (
              <button
                key={value}
                type="button"
                role="radio"
                aria-checked={kind === value}
                data-testid={`telegram-kind-${value}`}
                onClick={() => {
                  setKind(value);
                  setCode("");
                  setCodeError(null);
                }}
                className={cn(
                  "flex h-11 items-center justify-center gap-2 rounded-lg border text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-spot-text",
                  kind === value ? "border-ink bg-ink text-background" : "border-line2 bg-card text-ink hover:border-ink",
                )}
              >
                <Icon className="size-4" />
                {label}
              </button>
            ))}
          </div>

          {failure ? (
            <div className="flex flex-col gap-3" data-testid="telegram-connect-failed">
              <p className="text-sm text-destructive">{intl.formatMessage(failure)}</p>
              {current?.failureCode === "account_limit" && next.kind === "trial" && (
                <Button
                  variant="accent"
                  className={cn(ROW_BUTTON, "self-start")}
                  data-testid="telegram-connect-start-plan"
                  onClick={() => {
                    onOpenChange(false);
                    next.act();
                  }}
                >
                  {next.label}
                </Button>
              )}
              <Button variant="outline" className={cn(ROW_BUTTON, "self-start")} onClick={() => {
                  setCode("");
                  setCodeError(null);
                  setAttempt((n) => n + 1);
                }}>
                {intl.formatMessage({ id: "connectors.telegram.retry", defaultMessage: "Try again" })}
              </Button>
            </div>
          ) : held?.chat ? (
            <form
              className="flex min-w-0 flex-col gap-3"
              data-testid="telegram-connect-confirm"
              onSubmit={(event) => {
                event.preventDefault();
                void confirm();
              }}
            >
              <p className="text-sm font-medium break-words">
                {intl.formatMessage(
                  { id: "connectors.telegram.confirm.title", defaultMessage: "Connect {chat}?" },
                  { chat: held.chat.title },
                )}
              </p>
              <p className="text-sm text-muted-foreground break-words">
                {intl.formatMessage(
                  {
                    id: "connectors.telegram.confirm.by",
                    defaultMessage: "Added in Telegram by {person}. Type the code the bot sent there.",
                  },
                  {
                    person:
                      [held.added_by?.name, held.added_by?.username ? `@${held.added_by.username}` : null]
                        .filter(Boolean)
                        .join(" ") || "Telegram",
                  },
                )}
              </p>
              <div className="flex min-w-0 items-center gap-2">
                <Input
                  value={code}
                  onChange={(event) => setCode(event.target.value.replace(/\D/g, "").slice(0, 6))}
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  aria-label={intl.formatMessage({ id: "connectors.telegram.confirm.code", defaultMessage: "Code from Telegram" })}
                  placeholder="000000"
                  className="ph-no-capture h-11 w-36 font-mono tracking-widest sm:h-10"
                  data-testid="telegram-confirm-code"
                />
                <Button type="submit" className={ROW_BUTTON} disabled={code.length < 6 || confirming} data-testid="telegram-confirm">
                  {confirming && <Loader2 className="mr-1.5 size-4 animate-spin" />}
                  {intl.formatMessage({ id: "connectors.telegram.confirm.submit", defaultMessage: "Connect" })}
                </Button>
              </div>
              {codeError && <p className="text-sm text-destructive" role="alert">{codeError}</p>}
            </form>
          ) : (
            <>
              <ol className="flex min-w-0 flex-col gap-4" data-testid="telegram-connect-steps">
                {steps.map((step, index) => (
                  <li key={index} className="flex min-w-0 gap-3">
                    <StepTick state={step.done ? "done" : "open"} number={index + 1} />
                    <div className="flex min-w-0 flex-1 flex-col gap-2.5 pt-px text-sm leading-relaxed">
                      <p>{step.text}</p>
                      {!step.done && step.action}
                    </div>
                  </li>
                ))}
              </ol>
              <p
                className="flex items-center gap-2 text-xs text-muted-foreground"
                aria-live="polite"
                data-testid="telegram-connect-waiting"
              >
                <Loader2 className={cn("size-3.5", start ? "animate-spin" : "opacity-0")} />
                {intl.formatMessage({ id: "connectors.telegram.waiting", defaultMessage: "Waiting for Telegram…" })}
              </p>
            </>
          )}

          <div className="flex justify-end">
            <Button variant="outline" className={ROW_BUTTON} onClick={() => onOpenChange(false)}>
              {intl.formatMessage({ id: "connectors.drawer.cancel", defaultMessage: "Cancel" })}
            </Button>
          </div>
        </div>
      </ResponsiveModalContent>
    </ResponsiveModal>
  );
}
