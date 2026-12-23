import { FormattedMessage } from "react-intl"

/** What a Publish now confirm says when the post is queued for that channel: the server cancels it with the publish. */
export function ReplacesScheduleNote() {
  return (
    <FormattedMessage
      id="publish_now.replaces_schedule"
      defaultMessage="The scheduled delivery is cancelled, so it goes out only once."
    />
  )
}
