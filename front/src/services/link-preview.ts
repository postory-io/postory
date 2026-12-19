/**
 * Link preview API service
 */
import { apiRequest } from "./api";

export interface LinkPreviewData {
  url: string;
  title: string | null;
  description: string | null;
  image: string | null;
  siteName: string | null;
  favicon: string | null;
}

interface BackendLinkPreview {
  url: string;
  title: string | null;
  description: string | null;
  image: string | null;
  site_name: string | null;
  favicon: string | null;
}

/** One promise per URL: cards that ask for the same link at once share one request, and a meaningful preview is
 *  kept for the tab's life. An empty or failed one is dropped once it settles, so a later call asks again (a page
 *  whose metadata appears later, a transient error). */
const previews = new Map<string, Promise<LinkPreviewData | null>>();

export function fetchLinkPreview(url: string): Promise<LinkPreviewData | null> {
  const known = previews.get(url);
  if (known) return known;
  const pending = loadLinkPreview(url).then((result) => {
    if (!result) previews.delete(url);
    return result;
  });
  previews.set(url, pending);
  return pending;
}

async function loadLinkPreview(url: string): Promise<LinkPreviewData | null> {
  try {
    const data = await apiRequest<BackendLinkPreview>(
      `/api/link-preview?url=${encodeURIComponent(url)}`
    );

    // Only return if we got meaningful data
    if (!data.title && !data.description && !data.image) return null;

    return {
      url: data.url,
      title: data.title,
      description: data.description,
      image: data.image,
      siteName: data.site_name,
      favicon: data.favicon,
    };
  } catch {
    return null;
  }
}
