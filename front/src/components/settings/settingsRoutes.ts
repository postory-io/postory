/** Legacy tabs from emails, notifications and bookmarked Settings/MCP pages. */
export function legacySettingsHref(params: URLSearchParams): string | null {
  const routes: Record<string, string> = {
    general: "/settings/general",
    notifications: "/settings/general",
    "ai-instructions": "/settings/ai-instructions",
    feeds: "/settings/feeds",
    keys: "/settings/api-keys",
    "api-keys": "/settings/api-keys",
    webhooks: "/settings/webhooks",
    mcp: "/settings/ai-apps",
  };
  const tab = params.get("tab") ?? "";
  const route = Object.hasOwn(routes, tab) ? routes[tab] : undefined;
  if (!route) return null;
  const query = new URLSearchParams(params);
  if (tab === "mcp") query.delete("tab");
  return query.size ? `${route}?${query}` : route;
}

export function settingsSearchParams(values: Record<string, string | string[] | undefined>): URLSearchParams {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (Array.isArray(value)) value.forEach((item) => params.append(key, item));
    else if (value !== undefined) params.append(key, value);
  }
  return params;
}
