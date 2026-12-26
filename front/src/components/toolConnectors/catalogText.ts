import type { IntlShape, MessageDescriptor } from "react-intl"

import type { ToolConnectorCatalogEntry } from "@/services/toolConnectors"

/** What each service of the catalogue is for, by its slug (the back's `tool_connectors/catalog.py`). English shows
 *  the server's own line; so does a service this table does not know, in every language. */
const CATALOG_DESCRIPTIONS: Record<string, MessageDescriptor> = {
  socialscraper: { id: "tool_connectors.catalog.socialscraper", defaultMessage: "Search social media and read public posts, comments, profiles and videos on 17 networks." },
  notion: { id: "tool_connectors.catalog.notion", defaultMessage: "Turn your notes, docs and content calendars into posts." },
  canva: { id: "tool_connectors.catalog.canva", defaultMessage: "Find your designs and brand assets for a post." },
  airtable: { id: "tool_connectors.catalog.airtable", defaultMessage: "Read your content plans and idea bases." },
  miro: { id: "tool_connectors.catalog.miro", defaultMessage: "Pull ideas and notes from your boards." },
  trello: { id: "tool_connectors.catalog.trello", defaultMessage: "Work from the cards on your content boards." },
  beehiiv: { id: "tool_connectors.catalog.beehiiv", defaultMessage: "Repurpose your newsletter posts for social." },
  descript: { id: "tool_connectors.catalog.descript", defaultMessage: "Use your video and podcast transcripts in posts." },
  zapier: { id: "tool_connectors.catalog.zapier", defaultMessage: "Reach the apps you automate with Zapier." },
  higgsfield: { id: "tool_connectors.catalog.higgsfield", defaultMessage: "Use the AI images and videos you made in Higgsfield." },
  heygen: { id: "tool_connectors.catalog.heygen", defaultMessage: "Use your AI avatar videos in posts." },
  suno: { id: "tool_connectors.catalog.suno", defaultMessage: "Use the songs and tracks you made in Suno." },
  elevenlabs: { id: "tool_connectors.catalog.elevenlabs", defaultMessage: "Use your voiceovers and the audio, images and video you made in ElevenLabs." },
  minimax: { id: "tool_connectors.catalog.minimax", defaultMessage: "Use your MiniMax voices, videos and files, and make speech with your voices." },
  make: { id: "tool_connectors.catalog.make", defaultMessage: "Run your Make scenarios and reach the apps they connect." },
  clickup: { id: "tool_connectors.catalog.clickup", defaultMessage: "Work from the tasks and docs in your content plan." },
  monday: { id: "tool_connectors.catalog.monday", defaultMessage: "Read your content calendars and boards." },
  readwise: { id: "tool_connectors.catalog.readwise", defaultMessage: "Turn your saved articles and highlights into posts." },
  wordpress: { id: "tool_connectors.catalog.wordpress", defaultMessage: "Repurpose your blog posts for social." },
  webflow: { id: "tool_connectors.catalog.webflow", defaultMessage: "Repurpose your site's blog and CMS items." },
  wix: { id: "tool_connectors.catalog.wix", defaultMessage: "Repurpose your Wix site's blog posts." },
  granola: { id: "tool_connectors.catalog.granola", defaultMessage: "Turn your meeting notes into posts." },
  fireflies: { id: "tool_connectors.catalog.fireflies", defaultMessage: "Use your call and podcast transcripts in posts." },
  cloudinary: { id: "tool_connectors.catalog.cloudinary", defaultMessage: "Find the images and videos in your Cloudinary library." },
  apify: { id: "tool_connectors.catalog.apify", defaultMessage: "Pull trends and posts from the web with your Apify scrapers." },
}

export function catalogDescription(intl: IntlShape, entry: Pick<ToolConnectorCatalogEntry, "slug" | "description">): string {
  const line = Object.hasOwn(CATALOG_DESCRIPTIONS, entry.slug) ? CATALOG_DESCRIPTIONS[entry.slug] : undefined
  return line && !intl.locale.startsWith("en") ? intl.formatMessage(line) : entry.description
}
