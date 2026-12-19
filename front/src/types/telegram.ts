export interface TelegramLinkResponse {
  deep_link: string;
  qr_data_url: string;
  bot_username: string;
  expires_at: string;
  token: string;
}

export interface TelegramStatusResponse {
  connected: boolean;
  tg_username?: string | null;
  tg_first_name?: string | null;
  connected_at?: string | null;
  bot_username?: string | null;
  /** False on a server with no Telegram bot, where nothing offers to connect it; missing (an older server) reads as true. */
  available?: boolean;
}

export interface TelegramDisconnectResponse {
  disconnected: boolean;
}

export interface TelegramTestResponse {
  sent: boolean;
  detail?: string | null;
}
