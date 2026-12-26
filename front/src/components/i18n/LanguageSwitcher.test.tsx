/** Choosing a language: remembered in the browser, saved to the account, the page turned to it. */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render } from "@testing-library/react";
import { FormattedMessage } from "react-intl";

import { IntlProvider } from "@/components/IntlProvider";
import { writeLocaleCookie, readLocaleCookie } from "@/lib/i18n/localeCookie";
import { clearAuthToken, setAuthToken } from "@/services/api";
import { updateProfile } from "@/services/auth";
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render";
import { setPathname } from "@/test/setup";
import { stubLocation } from "@/test/fakes/browser";

import { PageLanguages } from "./PageLanguages";
import { LanguageSwitcher } from "./LanguageSwitcher";
import { useAccountLanguage } from "./useAccountLanguage";

const account = vi.hoisted(() => ({ user: null as null | { id?: string; is_email_verified: boolean; locale: string | null }, isLoading: false, refreshUser: async () => {} }));
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => account }));
vi.mock("@/services/auth", () => ({ updateProfile: vi.fn() }));

beforeEach(() => {
  account.user = null;
  account.isLoading = false;
  clearAuthToken();
  vi.mocked(updateProfile).mockReset().mockResolvedValue({} as never);
  writeLocaleCookie("en");
});

async function choose(name: string) {
  renderWithProviders(<LanguageSwitcher />);
  await userEvent.click(screen.getByTestId("language-switcher"));
  await userEvent.click(screen.getByText(name));
}

describe("LanguageSwitcher", () => {



  it("saves it to the account and redraws an app page in place, what was typed still there", async () => {
    const location = stubLocation("http://localhost/calendar");
    setPathname("/calendar");
    account.user = { is_email_verified: true, locale: null };
    render(
      <IntlProvider>
        <LanguageSwitcher />
        <input aria-label="name" />
        <FormattedMessage id="language.title" defaultMessage="Language" />
      </IntlProvider>,
    );
    await userEvent.type(screen.getByLabelText("name"), "half a word");
    await userEvent.click(screen.getByTestId("language-switcher"));
    await userEvent.click(screen.getByText("Español"));

    expect(await screen.findByText("Idioma")).toBeInTheDocument();
    expect(screen.getByLabelText("name")).toHaveValue("half a word");
    expect(document.documentElement.lang).toBe("es");
    expect(updateProfile).toHaveBeenCalledWith({ locale: "es" });
    expect(readLocaleCookie()).toBe("es");
    expect(location.reload).not.toHaveBeenCalled();
  });

  it("saves a choice made before the account has loaded", async () => {
    stubLocation("http://localhost/pricing");
    setPathname("/pricing");
    account.isLoading = true;
    setAuthToken("t");
    await choose("Deutsch");

    await waitFor(() => expect(updateProfile).toHaveBeenCalledWith({ locale: "de" }));
  });

  it("saves the language already shown to an account that had none", async () => {
    setPathname("/calendar");
    account.user = { is_email_verified: true, locale: null };
    await choose("English");
    await waitFor(() => expect(updateProfile).toHaveBeenCalledWith({ locale: "en" }));
  });

  it("changes nothing when the account could not save it", async () => {
    const location = stubLocation("http://localhost/calendar");
    setPathname("/calendar");
    account.user = { is_email_verified: true, locale: null };
    vi.mocked(updateProfile).mockRejectedValue(new Error("down"));
    await choose("Español");

    await waitFor(() => expect(updateProfile).toHaveBeenCalled());
    expect(location.reload).not.toHaveBeenCalled();
    expect(readLocaleCookie()).toBe("en");
  });
});

describe("the account's language on a new device", () => {
  const Page = () => {
    useAccountLanguage();
    return <FormattedMessage id="language.title" defaultMessage="Language" />;
  };

  it("wins over the browser's, and one that was never chosen leaves the browser's", async () => {
    stubLocation("http://localhost/calendar");
    setPathname("/calendar");
    account.user = { is_email_verified: true, locale: null };
    account.user.id = "never-chose";
    const { unmount } = render(<IntlProvider><Page /></IntlProvider>);
    expect(screen.getByText("Language")).toBeInTheDocument();
    expect(readLocaleCookie()).toBe("en");
    unmount();

    account.user = { id: "german", is_email_verified: true, locale: "de" };
    const german = render(<IntlProvider><Page /></IntlProvider>);
    expect(await screen.findByText("Sprache")).toBeInTheDocument();
    expect(readLocaleCookie()).toBe("de");
    german.unmount();

    // Picked since, and the app's frame mounts again with the account read before the pick.
    writeLocaleCookie("es");
    render(<IntlProvider locale="es"><Page /></IntlProvider>);
    expect(await screen.findByText("Idioma")).toBeInTheDocument();
    expect(readLocaleCookie()).toBe("es");
  });
});
