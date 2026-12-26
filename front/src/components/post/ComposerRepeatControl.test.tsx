/**
 * A failed read of the saved repeat is never shown as "no repeat" (ux audit 2,
 * R01): loading and error are their own states, the error offers Retry, and the
 * repeat cannot be changed while it is unknown.
 */
import { useMemo, type ComponentProps } from "react";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { getPostRepeat, setPostRepeat, type PostRepeat, type RepeatChoice } from "@/services/postRepeat";
import { deferred } from "@/test/support/deferred";
import { renderWith } from "@/test/render/providers";
import { ComposerRepeatControl } from "./ComposerRepeatControl";
import { useComposerSavedRepeat } from "./useComposerSavedRepeat";

vi.mock("@/services/postRepeat", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/postRepeat")>()),
  getPostRepeat: vi.fn(),
  setPostRepeat: vi.fn(),
  clearPostRepeat: vi.fn(),
}));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
const read = vi.mocked(getPostRepeat);
const write = vi.mocked(setPostRepeat);

const weekly: PostRepeat = {
  post_id: "post-1", interval: "1w", until: null, next_occurrence_at: null, source_post_id: null, paused_by_post_id: null, warnings: [],
};
/** The control over the composer's own read of the saved repeat. */
function Saved(props: Omit<ComponentProps<typeof ComposerRepeatControl>, "saved">) {
  const initialPost = useMemo(() => (props.postId ? { id: props.postId, replyTo: null } : null), [props.postId]);
  const { savedRepeat } = useComposerSavedRepeat({ open: true, initialPost });
  return <ComposerRepeatControl {...props} saved={savedRepeat} />;
}
const mount = () => renderWith(
  <Saved postId="post-1" scheduled hasXTarget={false} pending={null} onPendingChange={() => {}} />,
);

beforeEach(() => { read.mockReset(); write.mockReset(); });

describe("ComposerRepeatControl saved-repeat read", () => {
  it("is locked while the read is in flight", async () => {
    const answer = deferred<PostRepeat>();
    read.mockReturnValue(answer.promise);
    mount();
    expect(screen.getByTestId("composer-repeat-trigger")).toBeDisabled();
    answer.resolve(weekly);
    await waitFor(() => expect(screen.getByTestId("composer-repeat-trigger")).toHaveTextContent("Repeats every week"));
    expect(screen.getByTestId("composer-repeat-trigger")).toBeEnabled();
  });

  it("a failed read says so, cannot be changed, and Retry reads it again", async () => {
    read.mockRejectedValueOnce(new Error("500")).mockResolvedValueOnce(weekly);
    mount();
    const trigger = screen.getByTestId("composer-repeat-trigger");
    await waitFor(() => expect(trigger).toHaveTextContent("Couldn't load the repeat"));
    expect(trigger).not.toHaveTextContent(/^Repeat$/);
    expect(trigger).toBeDisabled();
    await userEvent.click(trigger);
    expect(screen.queryByTestId("composer-repeat-menu")).toBeNull();
    expect(write).not.toHaveBeenCalled();

    await userEvent.click(screen.getByTestId("composer-repeat-retry"));
    await waitFor(() => expect(screen.getByTestId("composer-repeat-trigger")).toHaveTextContent("Repeats every week"));
    expect(read).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("composer-repeat-retry")).toBeNull();
    expect(screen.getByTestId("composer-repeat-trigger")).toBeEnabled();
  });
});

describe("ComposerRepeatControl on a paused series", () => {
  it("says it is paused and links to the copy it waits on, with no next date", async () => {
    read.mockResolvedValue({ ...weekly, paused_by_post_id: "copy-1" });
    mount();
    const trigger = screen.getByTestId("composer-repeat-trigger");
    await waitFor(() => expect(trigger).toHaveTextContent("Repeats every week"));
    await userEvent.click(trigger);
    const note = screen.getByTestId("composer-repeat-next-copy");
    expect(note).toHaveTextContent("Paused: the latest copy is an unscheduled draft.");
    expect(note).not.toHaveTextContent("shows on the calendar");
    expect(screen.getByTestId("composer-repeat-paused-link"))
      .toHaveAttribute("href", "/calendar?view=list&status=drafts&focus=copy-1");
  });

  it("a running series shows no pause", async () => {
    read.mockResolvedValue({ ...weekly, next_occurrence_at: "2099-01-12T09:00:00Z" });
    mount();
    await waitFor(() => expect(screen.getByTestId("composer-repeat-trigger")).toBeEnabled());
    await userEvent.click(screen.getByTestId("composer-repeat-trigger"));
    expect(screen.getByTestId("composer-repeat-next-copy")).toHaveTextContent("Next copy goes out");
    expect(screen.queryByTestId("composer-repeat-paused-link")).toBeNull();
  });
});

describe("ComposerRepeatControl on a network that takes no repeat", () => {
  const REFUSED = "YouTube doesn't allow repeating posts";
  const control = (pending: RepeatChoice | null, onPendingChange = vi.fn()) => {
    renderWith(<Saved postId={null} scheduled={false} hasXTarget={false} pending={pending}
      onPendingChange={onPendingChange} refused={REFUSED} />);
    return onPendingChange;
  };

  it("is off and says why", () => {
    control(null);
    expect(screen.getByTestId("composer-repeat-trigger")).toBeDisabled();
    expect(screen.getByText(REFUSED)).toBeInTheDocument();
  });

  it("a repeat picked before the account was added can only be turned off", async () => {
    const changed = control({ interval: "1w", until: null });
    await userEvent.click(screen.getByTestId("composer-repeat-trigger"));
    for (const choice of screen.getAllByRole("radio")) expect(choice).toBeDisabled();
    expect(screen.queryByTestId("composer-repeat-until")).toBeNull();
    await userEvent.click(screen.getByTestId("composer-repeat-clear"));
    expect(changed).toHaveBeenCalledWith(null);
  });
});
