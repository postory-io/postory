import { useIntl } from "react-intl";

import { GROUP_LABELS, PAGE_LABELS, TAG_LABELS, type DocsGroupKey, type DocsNavItem, type DocsPageKey } from "./docsRoutes";

/** The docs' page, group and tag names in the reader's language. */
export function useDocsLabels() {
  const intl = useIntl();
  const page = (key: DocsPageKey) => intl.formatMessage(PAGE_LABELS[key]);
  const tag = (name: string) => (TAG_LABELS[name] ? intl.formatMessage(TAG_LABELS[name]) : name);
  const group = (key: DocsGroupKey) => intl.formatMessage(GROUP_LABELS[key]);
  /** A sidebar link's text: the reference index reads "All endpoints" under its group's name. */
  const item = (entry: DocsNavItem) =>
    entry.tag !== undefined
      ? tag(entry.tag)
      : entry.page === "reference"
        ? intl.formatMessage({ id: "docs_api.all_endpoints", defaultMessage: "All endpoints" })
        : page(entry.page ?? "overview");
  /** The H1 and the pager's name for a page. */
  const title = (entry: DocsNavItem) => (entry.tag !== undefined ? tag(entry.tag) : page(entry.page ?? "overview"));
  return { page, tag, group, item, title };
}
