import { GUIDES_URL } from "@/edition/site";
import type { MessageDescriptor } from "react-intl";

import { CONNECT_TAB_HREF } from "@/components/mcp/guide";
import { isPlatformId, type PlatformId } from "@/lib/connectablePlatforms";
import type { components } from "@/types/api.generated";

type HomeSetup = components["schemas"]["HomeSetupRead"];

export type SetupClient = NonNullable<HomeSetup["setup_client"]>;
export const PATHS = {
  channels: ["instagram", "linkedin", "x", "facebook", "youtube", "threads"],
  apps: ["chatgpt", "claude", "codex"],
  automation: ["n8n", "make", "zapier", "api"],
} as const;
export type SetupPath = keyof typeof PATHS;
export type Service = (typeof PATHS)[SetupPath][number];
export const SERVICE_NAME: Record<Service, string> = {
  instagram: "Instagram", linkedin: "LinkedIn", x: "X",
  facebook: "Facebook", youtube: "YouTube", threads: "Threads",
  chatgpt: "ChatGPT", claude: "Claude", codex: "Codex",
  n8n: "n8n", make: "Make", zapier: "Zapier", api: "REST API",
};

export const PATH_LABELS: Record<SetupPath, MessageDescriptor> = {
  channels: { id: "start.setup.channels", defaultMessage: "Channels" },
  apps: { id: "start.setup.apps", defaultMessage: "AI apps" },
  automation: { id: "start.setup.automation", defaultMessage: "Automations" },
};

export function pathFor(service: Service): SetupPath {
  if (isPlatformId(service)) return "channels";
  if (service === "chatgpt" || service === "claude" || service === "codex") return "apps";
  return "automation";
}

export function suggestedClient(setup: HomeSetup): SetupClient | null {
  if (setup.key_pending && setup.setup_client !== "n8n") return "api";
  return setup.setup_client ?? null;
}

/** The Postory node's install guide; without one, API keys, which names the node's Base URL. */
export const NODE_GUIDE = GUIDES_URL === null ? "/settings/api-keys" : `${GUIDES_URL}/integrations/n8n#install`;
export const API_GUIDE = "/docs/api/quickstart";
export const N8N_MCP = `${CONNECT_TAB_HREF}&client=n8n`;

/** Where an AI app's or an automation's setup starts; a channel opens the picker in place (`SetupCard`). */
export function serviceHref(service: Exclude<Service, PlatformId>, pending = false) {
  switch (service) {
    case "n8n":
    case "api":
      return pending ? (service === "api" ? API_GUIDE : NODE_GUIDE) : "/settings/api-keys";
    default: {
      const client = { chatgpt: "chatgpt-web", claude: "claude-web", codex: "codex-cli", make: "make", zapier: "zapier" }[service];
      return `${CONNECT_TAB_HREF}&client=${client}`;
    }
  }
}

export const KEY_CTA = { id: "start.setup.keys", defaultMessage: "Open API keys" };
export function keyAction(client: "api" | "n8n", pending = false) {
  if (!pending) return KEY_CTA;
  return client === "n8n"
    ? { id: "start.setup.install", defaultMessage: "Set up the node" }
    : { id: "start.setup.test", defaultMessage: "See how to test" };
}
