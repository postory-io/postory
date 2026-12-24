/**
 * This copy's link to Postory Cloud (`/api/cloud-link`, `back/app/schemas/cloud_link.py`): the open edition's
 * alone, so its shapes are written here (the generated types come from the cloud's routes).
 */
import { fetchNetworks } from "@/services/networks";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { apiRequest } from "./api";

export interface CloudAccountFacts {
  email: string;
  name: string | null;
  access: string;
  plan: string | null;
  credits: number;
  ai: { text: boolean; media: boolean };
  networks: string[];
}

export interface CloudSocialAccount {
  id: string;
  platform: string;
  username: string | null;
  name: string | null;
  problem: "needs_reconnect" | "paused" | "connected_here" | null;
}

export interface CloudRefusal {
  kind: "label" | "folder" | "media" | "skill" | "post";
  id: string;
  title: string | null;
  code: string | null;
  message: string | null;
}

export interface CloudLink {
  linked: boolean;
  url: string;
  from_env: boolean;
  /** POSTORY_CLOUD_KEY is set on the server: it links the owner, and no one links by hand. */
  key_in_settings?: boolean;
  account: CloudAccountFacts | null;
  accounts: CloudSocialAccount[];
  use_ai: boolean;
  /** Anyone may sign up here: the cloud's AI stays off. */
  open_registration?: boolean;
  ai_choice: boolean;
  own_ai_key: boolean;
  sync_content: boolean;
  linked_at: string | null;
  synced_at: string | null;
  /** Content sync is on and not all of it is over yet. */
  catching_up?: boolean;
  error: string | null;
  error_at: string | null;
  refused_count: number;
  refused: CloudRefusal[];
}

/** The link decides which networks can be connected: the page's own list is read again. */
async function readNetworksAgain(): Promise<void> {
  await fetchNetworks().then(setNetworksCatalog, () => {});
}

export const readCloudLink = () => apiRequest<CloudLink>("/api/cloud-link", { method: "GET" });

export async function makeCloudLink(key: string): Promise<CloudLink> {
  const link = await apiRequest<CloudLink>("/api/cloud-link", { method: "POST", body: { key }, retryIdempotent: false });
  await readNetworksAgain();
  return link;
}

export const changeCloudLink = (choices: { use_ai?: boolean; sync_content?: boolean }) =>
  apiRequest<CloudLink>("/api/cloud-link", { method: "PATCH", body: choices });

export const syncCloudLink = () => apiRequest<CloudLink>("/api/cloud-link/sync", { method: "POST" });

export async function endCloudLink(): Promise<void> {
  await apiRequest<void>("/api/cloud-link", { method: "DELETE" });
  await readNetworksAgain();
}
