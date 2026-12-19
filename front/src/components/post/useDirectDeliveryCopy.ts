import { useIntl } from "react-intl"

/** The Studio card's "Publishing in progress" lines while a direct publish runs; all undefined otherwise. */
export function useDirectDeliveryCopy(activeCount: number, hasScheduledRows: boolean) {
  const { formatMessage } = useIntl()
  if (activeCount === 0) return { title: undefined, description: undefined, badge: undefined }
  return {
    title: formatMessage({ id: "posts.card.publishing_title", defaultMessage: "Publishing in progress" }),
    description: hasScheduledRows
      ? formatMessage(
        { id: "posts.card.publishing_body_scheduled", defaultMessage: "Sending the selected versions to {count, plural, one {# channel} other {# channels}} now; scheduled deliveries remain unchanged." },
        { count: activeCount },
      )
      : formatMessage(
        { id: "posts.card.publishing_body", defaultMessage: "Sending the selected versions to {count, plural, one {# channel} other {# channels}} now." },
        { count: activeCount },
      ),
    badge: formatMessage({ id: "posts.card.publishing_badge", defaultMessage: "Publishing" }),
  }
}
