import { apiRequest } from "./api";
import type {
  TelegramDisconnectResponse,
  TelegramLinkResponse,
  TelegramStatusResponse,
  TelegramTestResponse,
} from "@/types/telegram";

export async function createTelegramLink(): Promise<TelegramLinkResponse> {
  return apiRequest<TelegramLinkResponse>("/api/telegram/link", {
    method: "POST",
  });
}

export async function getTelegramStatus(): Promise<TelegramStatusResponse> {
  return apiRequest<TelegramStatusResponse>("/api/telegram/status", {
    method: "GET",
  });
}

export async function disconnectTelegram(): Promise<TelegramDisconnectResponse> {
  return apiRequest<TelegramDisconnectResponse>("/api/telegram", {
    method: "DELETE",
  });
}

export async function sendTelegramTestMessage(): Promise<TelegramTestResponse> {
  return apiRequest<TelegramTestResponse>("/api/telegram/test", {
    method: "POST",
  });
}
