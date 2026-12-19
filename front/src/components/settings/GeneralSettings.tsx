"use client";

import { useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { Loader2 } from "lucide-react";
import { FormattedMessage, useIntl } from "react-intl";
import { toast } from "sonner";

import { useAuth } from "@/hooks/useAuth";
import { ApiError } from "@/services/api";
import { failedActionText } from "@/lib/apiErrorText";
import {
  confirmEmail,
  updateProfile,
  changePassword,
  logoutAllDevices,
  setPassword,
} from "@/services/auth";
import {
  updateProfileSchema,
  changePasswordSchema,
  setPasswordSchema,
  type UpdateProfileFormData,
  type ChangePasswordFormData,
  type SetPasswordFormData,
} from "@/lib/validations/auth";
import { useLanguage } from "@/components/i18n/useLanguage";
import { FormInput } from "@/components/auth/FormInput";
import { AvatarField } from "@/components/settings/AvatarField";
import { DeleteAccountDialog } from "@/components/settings/DeleteAccountDialog";
import { PasswordRequirements } from "@/components/auth/PasswordRequirements";
import { Button } from "@/components/ui/button";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { isLocale, LOCALE_NAMES, LOCALES } from "@/lib/i18n/config";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
  CardFooter,
} from "@/components/ui/card";

/** An account that works with its address unconfirmed asks this server's mail for a link that confirms it. */
function ConfirmEmailLine() {
  const intl = useIntl();
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle");

  const send = async () => {
    setState("sending");
    try {
      await confirmEmail();
      setState("sent");
    } catch (error) {
      setState("idle");
      toast.error(failedActionText(error, intl, intl.formatMessage({ id: "settings.general.email_confirm_failed", defaultMessage: "Couldn't send the link." })));
    }
  };

  return (
    <div data-testid="email-confirm" className="flex flex-col gap-2 text-sm text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
      <p>
        {state === "sent"
          ? <FormattedMessage id="settings.general.email_confirm_sent" defaultMessage="Sent. Open the link in this browser." />
          : <FormattedMessage id="settings.general.email_unconfirmed" defaultMessage="Not confirmed: letters go only to a confirmed address." />}
      </p>
      {state !== "sent" && (
        <Button type="button" variant="outline" size="sm" disabled={state === "sending"} onClick={send}>
          {state === "sending" && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
          <FormattedMessage id="settings.general.email_confirm_send" defaultMessage="Send confirmation link" />
        </Button>
      )}
    </div>
  );
}

function ProfileCard() {
  const intl = useIntl();
  const { user, refreshUser } = useAuth();
  const [isSaving, setIsSaving] = useState(false);

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<UpdateProfileFormData>({
    resolver: zodResolver(updateProfileSchema),
    values: { name: user?.name || "" },
  });

  const onSubmit = async (data: UpdateProfileFormData) => {
    setIsSaving(true);
    try {
      await updateProfile({ name: data.name });
      await refreshUser();
      toast.success(intl.formatMessage({ id: "settings.general.profile_updated", defaultMessage: "Profile updated successfully." }));
    } catch (error) {
      toast.error(failedActionText(error, intl, intl.formatMessage({ id: "settings.general.profile_update_failed", defaultMessage: "Failed to update profile." })));
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle><FormattedMessage id="settings.general.profile_title" defaultMessage="Profile" /></CardTitle>
        <CardDescription>
          <FormattedMessage id="settings.general.profile_description" defaultMessage="Manage your personal information." />
        </CardDescription>
      </CardHeader>
      <form onSubmit={handleSubmit(onSubmit)}>
        <CardContent className="space-y-4">
          <AvatarField />
          <FormInput
            label={intl.formatMessage({ id: "settings.general.name_label", defaultMessage: "Name" })}
            {...register("name")}
            error={errors.name}
          />
          {/* readOnly, not disabled: a disabled input can't be focused,
              scrolled or selected on touch, so a value wider than the field
              (the User ID) would be unreadable and uncopyable on a phone. */}
          <FormInput
            label={intl.formatMessage({ id: "settings.general.email_label", defaultMessage: "Email" })}
            value={user?.email || ""}
            readOnly
            className="bg-muted text-muted-foreground"
          />
          {user?.email_confirmable && <ConfirmEmailLine />}
          <FormInput
            label={intl.formatMessage({ id: "settings.general.user_id_label", defaultMessage: "User ID" })}
            value={user?.id || ""}
            readOnly
            className="bg-muted text-muted-foreground"
          />
        </CardContent>
        <CardFooter className="pt-4">
          <Button type="submit" disabled={isSaving}>
            {isSaving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            <FormattedMessage id="settings.general.save" defaultMessage="Save" />
          </Button>
        </CardFooter>
      </form>
    </Card>
  );
}

function LanguageCard() {
  const intl = useIntl();
  const { locale, pending, pick } = useLanguage();
  const title = intl.formatMessage({ id: "language.title", defaultMessage: "Language" });
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>
          <FormattedMessage
            id="language.description"
            defaultMessage="The language of Postory's pages, on every device you sign in on. The agent answers in the language you write in."
          />
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Select value={pending ?? locale} disabled={pending !== null} onValueChange={(value) => isLocale(value) && void pick(value)}>
          <SelectTrigger aria-label={title} className="w-full sm:w-64" data-testid="language-select">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {LOCALES.map((code) => (
              <SelectItem key={code} value={code} lang={code}>
                {LOCALE_NAMES[code]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </CardContent>
    </Card>
  );
}

function ChangePasswordCard() {
  const intl = useIntl();
  const { user, refreshUser } = useAuth();
  const hasPassword = user?.has_password ?? false;
  const [isSaving, setIsSaving] = useState(false);

  const changeForm = useForm<ChangePasswordFormData>({
    resolver: zodResolver(changePasswordSchema),
    defaultValues: {
      current_password: "",
      new_password: "",
      new_password_confirm: "",
    },
  });

  const setForm = useForm<SetPasswordFormData>({
    resolver: zodResolver(setPasswordSchema),
    defaultValues: {
      new_password: "",
      new_password_confirm: "",
    },
  });

  const onChangePassword = async (data: ChangePasswordFormData) => {
    setIsSaving(true);
    try {
      await changePassword(data);
      await refreshUser();
      changeForm.reset();
      toast.success(
        intl.formatMessage({ id: "settings.general.password_changed", defaultMessage: "Password changed. You've been signed out on other devices." }),
      );
    } catch (error) {
      const passwordChangeFailed = intl.formatMessage({ id: "settings.general.password_change_failed", defaultMessage: "Failed to change password." });
      if (error instanceof ApiError) {
        if (error.code === "current_password_incorrect") {
          changeForm.setError("current_password", {
            message: intl.formatMessage({ id: "settings.general.current_password_incorrect", defaultMessage: "Current password is incorrect" }),
          });
        } else {
          toast.error(failedActionText(error, intl, passwordChangeFailed));
        }
      } else {
        toast.error(passwordChangeFailed);
      }
    } finally {
      setIsSaving(false);
    }
  };

  const onSetPassword = async (data: SetPasswordFormData) => {
    setIsSaving(true);
    try {
      await setPassword(data);
      await refreshUser();
      setForm.reset();
      toast.success(intl.formatMessage({ id: "settings.general.password_set", defaultMessage: "Password set successfully." }));
    } catch (error) {
      toast.error(failedActionText(error, intl, intl.formatMessage({ id: "settings.general.password_set_failed", defaultMessage: "Failed to set password." })));
    } finally {
      setIsSaving(false);
    }
  };

  if (hasPassword) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>
            <FormattedMessage id="settings.general.change_password_title" defaultMessage="Change Password" />
          </CardTitle>
          <CardDescription>
            <FormattedMessage id="settings.general.change_password_description" defaultMessage="Update your password to keep your account secure. Changing it signs you out on other devices and disconnects your AI agents and API keys, and posts they scheduled won't go out. Connect them again afterwards." />
          </CardDescription>
        </CardHeader>
        <form onSubmit={changeForm.handleSubmit(onChangePassword)}>
          <CardContent className="space-y-4">
            <FormInput
              label={intl.formatMessage({ id: "settings.general.current_password_label", defaultMessage: "Current Password" })}
              type="password"
              {...changeForm.register("current_password")}
              error={changeForm.formState.errors.current_password}
            />
            <FormInput
              label={intl.formatMessage({ id: "settings.general.new_password_label", defaultMessage: "New Password" })}
              type="password"
              {...changeForm.register("new_password")}
              error={changeForm.formState.errors.new_password}
            />
            <PasswordRequirements password={changeForm.watch("new_password") || ""} />
            <FormInput
              label={intl.formatMessage({ id: "settings.general.confirm_password_label", defaultMessage: "Confirm New Password" })}
              type="password"
              {...changeForm.register("new_password_confirm")}
              error={changeForm.formState.errors.new_password_confirm}
            />
          </CardContent>
          <CardFooter className="pt-4">
            <Button type="submit" disabled={isSaving}>
              {isSaving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              <FormattedMessage id="settings.general.change_password_submit" defaultMessage="Change Password" />
            </Button>
          </CardFooter>
        </form>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <FormattedMessage id="settings.general.set_password_title" defaultMessage="Set Password" />
        </CardTitle>
        <CardDescription>
          <FormattedMessage id="settings.general.set_password_description" defaultMessage="Set a password so you can also log in with email and password." />
        </CardDescription>
      </CardHeader>
      <form onSubmit={setForm.handleSubmit(onSetPassword)}>
        <CardContent className="space-y-4">
          <FormInput
            label={intl.formatMessage({ id: "settings.general.new_password_label", defaultMessage: "New Password" })}
            type="password"
            {...setForm.register("new_password")}
            error={setForm.formState.errors.new_password}
          />
          <PasswordRequirements password={setForm.watch("new_password") || ""} />
          <FormInput
            label={intl.formatMessage({ id: "settings.general.confirm_password_label", defaultMessage: "Confirm New Password" })}
            type="password"
            {...setForm.register("new_password_confirm")}
            error={setForm.formState.errors.new_password_confirm}
          />
        </CardContent>
        <CardFooter className="pt-4">
          <Button type="submit" disabled={isSaving}>
            {isSaving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            <FormattedMessage id="settings.general.set_password_submit" defaultMessage="Set Password" />
          </Button>
        </CardFooter>
      </form>
    </Card>
  );
}

function ActiveSessionsCard() {
  const intl = useIntl();
  const { logout } = useAuth();
  const [isSigningOut, setIsSigningOut] = useState(false);

  const onSignOutEverywhere = async () => {
    setIsSigningOut(true);
    try {
      await logoutAllDevices();
      toast.success(intl.formatMessage({ id: "settings.general.signed_out_everywhere", defaultMessage: "Signed out on all devices." }));
      // The token that made that call is revoked too — this session is already
      // dead server-side, so clear it rather than leaving a UI that 401s on the
      // next click.
      logout();
    } catch (error) {
      toast.error(failedActionText(error, intl, intl.formatMessage({ id: "settings.general.sign_out_everywhere_failed", defaultMessage: "Failed to sign out everywhere." })));
      setIsSigningOut(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <FormattedMessage id="settings.general.sessions_title" defaultMessage="Active Sessions" />
        </CardTitle>
        <CardDescription>
          <FormattedMessage
            id="settings.general.sessions_description"
            defaultMessage="Sign out of Postory everywhere you're logged in — other browsers, other devices, and this one. This also disconnects your AI agents and API keys, and posts they scheduled won't go out. Use this if you think someone else has access to your account."
          />
        </CardDescription>
      </CardHeader>
      <CardFooter className="pt-4">
        {/* Confirmed first: one click signed out every device and disconnected every AI app. */}
        <AlertDialog>
          <AlertDialogTrigger asChild>
            <Button type="button" variant="outline" disabled={isSigningOut} data-testid="sign-out-everywhere">
              {isSigningOut && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              <FormattedMessage id="settings.general.sign_out_everywhere" defaultMessage="Sign out everywhere" />
            </Button>
          </AlertDialogTrigger>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>
                <FormattedMessage id="settings.general.sign_out_everywhere_confirm_title" defaultMessage="Sign out everywhere?" />
              </AlertDialogTitle>
              <AlertDialogDescription>
                <FormattedMessage
                  id="settings.general.sign_out_everywhere_confirm_body"
                  defaultMessage="You'll be signed out on every device, this one too. Your AI agents and API keys are disconnected, and posts they scheduled won't go out. Connect them again afterwards."
                />
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel disabled={isSigningOut}>
                <FormattedMessage id="common.cancel" defaultMessage="Cancel" />
              </AlertDialogCancel>
              <AlertDialogAction
                data-testid="sign-out-everywhere-confirm"
                disabled={isSigningOut}
                onClick={() => void onSignOutEverywhere()}
              >
                <FormattedMessage id="settings.general.sign_out_everywhere" defaultMessage="Sign out everywhere" />
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </CardFooter>
    </Card>
  );
}

function DeleteAccountCard() {
  return (
    <Card className="border-destructive">
      <CardHeader>
        <CardTitle>
          <FormattedMessage id="settings.general.delete_title" defaultMessage="Delete Account" />
        </CardTitle>
        <CardDescription>
          <FormattedMessage
            id="settings.general.delete_description"
            defaultMessage="Permanently delete your account. It will remove everything without possibility to restore."
          />
        </CardDescription>
      </CardHeader>
      <CardFooter>
        <DeleteAccountDialog />
      </CardFooter>
    </Card>
  );
}

export function GeneralSettings() {
  const { user } = useAuth();
  // Profile, password and sign-out-everywhere refuse an unverified email (401);
  // deleting the account does not, so that is what an unverified user gets.
  if (user?.is_email_verified === false) {
    return (
      <div className="flex flex-col gap-6">
        <LanguageCard />
        <DeleteAccountCard />
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-6">
      <ProfileCard />
      <LanguageCard />
      <ChangePasswordCard />
      <ActiveSessionsCard />
      <DeleteAccountCard />
    </div>
  );
}
