import { apiRequest } from "./api";
import { notifyConnectorsChanged } from "./connectors";
import type { ConnectorResponse } from "@/types/connector";

/** A Telegram chat Postory's bot posts in. */
export type TelegramChatKind = "channel" | "group";

export interface TelegramConnectStart {
  token: string;
  kind: TelegramChatKind;
  bot_username: string;
  /** The first step of both kinds: the bot's chat, Start pressed there. */
  start_link: string;
  /** Telegram's picker that adds the bot to the chat as an admin. */
  add_link: string;
  expires_at: string;
}

export interface TelegramConnectStatus {
  /** `confirm`: Telegram's checks passed; the chat waits for the code the bot sent whoever added it. */
  state: "waiting" | "started" | "confirm" | "connected" | "failed";
  code: string | null;
  connection: ConnectorResponse | null;
  /** `confirm`: the chat held for the code, and the Telegram user who added the bot. */
  chat?: { title: string; type?: string | null; username?: string | null } | null;
  added_by?: { name?: string | null; username?: string | null } | null;
}

/** A connect token and its deep links; the bot's webhook finishes the connect. */
export function startTelegramConnect(kind: TelegramChatKind, entryPoint?: string) {
  return apiRequest<TelegramConnectStart>("/api/accounts/telegram/connect", {
    method: "POST",
    body: { kind, entry_point: entryPoint ?? null },
  });
}

/** Where the connect stands; 404 `telegram_connect_expired` once its token lapsed. */
export async function readTelegramConnect(token: string) {
  const status = await apiRequest<TelegramConnectStatus>(
    `/api/accounts/telegram/connect/${encodeURIComponent(token)}`,
  );
  if (status.state === "connected") notifyConnectorsChanged();
  return status;
}

/**
 * Connect the held chat with the code the bot sent in Telegram: only this
 * token's own user can. 422 `telegram_code_wrong` (with `tries_left`) for a
 * wrong code; a status `failed` `confirm_failed` after too many.
 */
export async function confirmTelegramConnect(token: string, code: string) {
  const status = await apiRequest<TelegramConnectStatus>(
    `/api/accounts/telegram/connect/${encodeURIComponent(token)}/confirm`,
    { method: "POST", body: { code } },
  );
  if (status.state === "connected") notifyConnectorsChanged();
  return status;
}
