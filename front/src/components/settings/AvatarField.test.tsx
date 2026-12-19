/** The user's photo in Settings → General: saved on picking a file, removed only when it is their own. */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { ImageProcessingError } from "@/lib/imageProcessing";
import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { IntlWrapper, makeAuthValue } from "@/test/render/providers";

import { AvatarField } from "./AvatarField";

const square = vi.hoisted(() => vi.fn());
vi.mock("@/lib/imageProcessing", async (original) => ({
  ...(await original<typeof import("@/lib/imageProcessing")>()),
  squareImage: square,
}));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const refreshUser = vi.fn(async () => {});
const photo = () => new File(["photo"], "me.jpg", { type: "image/jpeg" });

function renderField(user = makeUser({ avatar_url: null })) {
  return render(
    <IntlWrapper>
      <AuthContext.Provider value={makeAuthValue({ user, refreshUser })}>
        <AvatarField />
      </AuthContext.Provider>
    </IntlWrapper>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  square.mockResolvedValue(new Blob(["small"], { type: "image/webp" }));
});

describe("AvatarField", () => {
  it("sends the small square in base64 and reads the account again", async () => {
    const sent = vi.fn();
    server.use(http.put(api("/api/profile/avatar"), async ({ request }) => {
      sent(await request.json());
      return HttpResponse.json(makeUser());
    }));
    renderField();

    expect(screen.getByTestId("avatar-upload")).toHaveTextContent(/^Upload photo$/);
    expect(screen.queryByTestId("avatar-remove")).toBeNull();
    await userEvent.upload(screen.getByTestId("avatar-input"), photo());

    await waitFor(() => expect(refreshUser).toHaveBeenCalledOnce());
    expect(sent).toHaveBeenCalledExactlyOnceWith({ image: btoa("small") });
    expect(toast.success).toHaveBeenCalledOnce();
  });

  it("offers Remove for an uploaded photo, not for the sign-in provider's", async () => {
    const removed = vi.fn();
    server.use(http.delete(api("/api/profile/avatar"), () => {
      removed();
      return HttpResponse.json(makeUser());
    }));
    const { unmount } = renderField(makeUser({ avatar_url: "https://lh3.googleusercontent.com/a" }));
    expect(screen.getByTestId("avatar-upload")).toHaveTextContent(/^Change photo$/);
    expect(screen.queryByTestId("avatar-remove")).toBeNull();
    unmount();

    renderField(makeUser({ avatar_url: "https://media.postory.io/u/avatar/1.webp", avatar_uploaded: true }));
    await userEvent.click(screen.getByTestId("avatar-remove"));
    await waitFor(() => expect(refreshUser).toHaveBeenCalledOnce());
    expect(removed).toHaveBeenCalledOnce();
  });

  it("says what went wrong and can be tried again", async () => {
    square.mockRejectedValueOnce(new ImageProcessingError("image_unreadable", "x"));
    server.use(http.put(api("/api/profile/avatar"), () => new HttpResponse("Bad gateway", { status: 502 })));
    renderField();

    await userEvent.upload(screen.getByTestId("avatar-input"), photo());
    await waitFor(() => expect(toast.error).toHaveBeenLastCalledWith("This image file is damaged or not a real image. Try exporting it again."));
    await userEvent.upload(screen.getByTestId("avatar-input"), photo());
    await waitFor(() => expect(toast.error).toHaveBeenLastCalledWith("Couldn't save your photo. Try again."));
    await userEvent.upload(screen.getByTestId("avatar-input"), new File(["x"], "a.pdf", { type: "application/pdf" }), { applyAccept: false });
    expect(toast.error).toHaveBeenLastCalledWith("Only JPEG, PNG, WebP and GIF images can be added");
    expect(refreshUser).not.toHaveBeenCalled();
    expect(screen.getByTestId("avatar-upload")).toBeEnabled();
  });
});
