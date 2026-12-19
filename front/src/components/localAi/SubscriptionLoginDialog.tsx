"use client"

import { useContext, useEffect, useRef, useState } from "react"
import { Check, Copy, ExternalLink, Loader2 } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { copyText } from "@/lib/copyText"
import { CommandCopy, START_COMMAND } from "@/components/localAi/CommandCopy"
import { useAccountChanged } from "@/components/localAi/useAccountChanged"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  ResponsiveModal, ResponsiveModalContent, ResponsiveModalDescription, ResponsiveModalHeader, ResponsiveModalTitle,
} from "@/components/ui/responsive-modal"
import { AuthContext } from "@/contexts/AuthContext"
import { failedActionText } from "@/lib/apiErrorText"
import { localAiProviders, providerName } from "@/lib/localAi"
import { claimSignInStart } from "@/lib/subscriptionLogin"
import {
  cancelSignIn, getSignIn, getSubscriptionAccounts, sendSignInCode, startSignIn,
  type SubscriptionAccount, type SubscriptionSignIn,
} from "@/services/localAi"

const POLL_MS = 1500
const UNDER_WAY: ReadonlySet<SubscriptionSignIn["state"]> = new Set(["starting", "waiting", "checking"])

/**
 * Signs a local subscription in, or switches its account, without a terminal: the local AI service runs the
 * provider's own login; this shows its sign-in page (and one-time code), or takes the code the page gives back.
 * Works the same on macOS, Windows and Linux. Closing it before the end keeps the login there was.
 */
export function SubscriptionLoginDialog({ provider, onClose }: { provider: string; onClose: () => void }) {
  const intl = useIntl()
  const user = useContext(AuthContext)?.user
  const accountChanged = useAccountChanged()
  const name = providerName(provider, localAiProviders(user))
  const [view, setView] = useState<SubscriptionSignIn | null>(null)
  const [requestError, setRequestError] = useState<string | null>(null)
  const [account, setAccount] = useState<SubscriptionAccount | null>(null)
  const started = useRef(false)
  const state = view?.state

  const requestFailed = (error: unknown) => {
    setRequestError(failedActionText(error, intl, intl.formatMessage({ id: "subscription_login.request_failed", defaultMessage: "Couldn't log in. Try again." })))
  }

  const start = () => {
    setView(null)
    setRequestError(null)
    startSignIn(provider).then((next) => setView(next), requestFailed)
  }

  // Opened over another window (the image generator, the post editor), that window's focus trap can stay on and take
  // every click here, so nothing can be typed: the windows under this one are inert while it is open.
  useEffect(() => {
    const under = Array.from(document.querySelectorAll<HTMLElement>('[role="dialog"]'))
      .filter((el) => !el.inert && !el.closest('[data-testid="subscription-login"]'))
    under.forEach((el) => { el.inert = true })
    return () => under.forEach((el) => { el.inert = false })
  }, [])

  // The first start; the state is empty already. Once, also under React's development double effects.
  useEffect(() => {
    if (started.current) return
    started.current = true
    const first = claimSignInStart() ? startSignIn : getSignIn
    first(provider).then((next) => setView(next), requestFailed)
  })

  // One read at a time; a read that fails is simply tried again.
  const [tick, setTick] = useState(0)
  useEffect(() => {
    if (!state || !UNDER_WAY.has(state)) return
    let live = true
    const timer = window.setTimeout(() => {
      getSignIn(provider).then(
        (next) => {
          if (!live) return
          setView(next)
          setTick((n) => n + 1)
        },
        () => { if (live) setTick((n) => n + 1) },
      )
    }, POLL_MS)
    return () => {
      live = false
      window.clearTimeout(timer)
    }
  }, [provider, state, tick])

  useEffect(() => {
    if (state !== "done") return
    accountChanged()
    getSubscriptionAccounts().then(
      (accounts) => setAccount(accounts.find((a) => a.key === provider) ?? null),
      () => {},
    )
  }, [state, provider, accountChanged])

  const close = () => {
    if (!state || UNDER_WAY.has(state)) void cancelSignIn(provider).catch(() => {})
    onClose()
  }

  const failed = requestError ?? (view && (view.state === "failed" || view.state === "idle") ? failureText(view) : null)

  function failureText(v: SubscriptionSignIn): string {
    if (v.reason === "code_rejected") return intl.formatMessage({ id: "subscription_login.code_rejected", defaultMessage: "That code wasn't accepted. Try again and paste the whole code." })
    if (v.reason === "expired") return intl.formatMessage({ id: "subscription_login.expired", defaultMessage: "The sign-in expired. Try again." })
    if (v.reason === "unavailable") return intl.formatMessage({ id: "model_sections.unavailable", defaultMessage: "Local AI isn't running. Run in the project folder:" })
    return intl.formatMessage({ id: "subscription_login.request_failed", defaultMessage: "Couldn't log in. Try again." })
  }

  return (
    <ResponsiveModal open onOpenChange={(open) => { if (!open) close() }} variant="dialog">
      <ResponsiveModalContent className="sm:max-w-md" classNameWrapper="gap-4 overflow-y-auto p-6" data-testid="subscription-login">
        <ResponsiveModalHeader className="px-0 text-left">
          <ResponsiveModalTitle>
            {intl.formatMessage({ id: "subscription_login.title", defaultMessage: "Log in to {name}" }, { name })}
          </ResponsiveModalTitle>
          <ResponsiveModalDescription>
            {intl.formatMessage({ id: "subscription_login.description", defaultMessage: "Postory uses this account for your {name} models." }, { name })}
          </ResponsiveModalDescription>
        </ResponsiveModalHeader>
        {failed ? (
          <div className="flex flex-col gap-3">
            <p role="alert" className="text-sm text-wait-text">{failed}</p>
            {view?.reason === "unavailable" && <CommandCopy command={START_COMMAND} />}
            <Button className="self-start" onClick={start}>
              {intl.formatMessage({ id: "subscription_login.retry", defaultMessage: "Try again" })}
            </Button>
          </div>
        ) : view?.state === "done" ? (
          <div className="flex flex-col gap-3">
            <p role="status" className="flex items-start gap-2 text-sm">
              <Check className="mt-0.5 size-4 shrink-0 text-spot-text" aria-hidden />
              <span className="min-w-0 break-words">
                {account?.email
                  ? intl.formatMessage({ id: "subscription_login.done_as", defaultMessage: "Logged in as {email}." }, { email: account.email })
                  : intl.formatMessage({ id: "subscription_login.done", defaultMessage: "You're logged in." })}
              </span>
            </p>
            {account?.state === "limited" && (
              <p className="text-sm text-wait-text">
                {intl.formatMessage({ id: "subscription_login.done_limited", defaultMessage: "This account's usage limit is reached too." })}
              </p>
            )}
            <Button className="self-start" onClick={onClose}>
              {intl.formatMessage({ id: "subscription_login.close", defaultMessage: "Done" })}
            </Button>
          </div>
        ) : view?.state === "waiting" && view.url ? (
          <SignInSteps provider={provider} view={view} url={view.url} onView={setView} onError={requestFailed} />
        ) : (
          <Waiting>
            {view?.state === "checking"
              ? intl.formatMessage({ id: "subscription_login.checking", defaultMessage: "Checking your login…" })
              : intl.formatMessage({ id: "subscription_login.starting", defaultMessage: "Getting the sign-in link…" })}
          </Waiting>
        )}
      </ResponsiveModalContent>
    </ResponsiveModal>
  )
}

function Waiting({ children }: { children: string }) {
  return (
    <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
      <Loader2 className="size-4 shrink-0 animate-spin" aria-hidden />
      {children}
    </p>
  )
}

/** The link to the provider's page, with its one-time code (Codex, Grok) or the field for the page's code. */
function SignInSteps({ provider, view, url, onView, onError }: {
  provider: string
  view: SubscriptionSignIn
  url: string
  onView: (view: SubscriptionSignIn) => void
  onError: (error: unknown) => void
}) {
  const intl = useIntl()
  const [code, setCode] = useState("")
  const [sending, setSending] = useState(false)
  const deviceCode = view.code

  const copy = (text: string, done: string) => {
    copyText(text).then(
      () => toast.success(done),
      () => toast.error(intl.formatMessage({ id: "subscription_login.copy_failed", defaultMessage: "Couldn't copy. Select it and copy it." })),
    )
  }
  const codeCopied = intl.formatMessage({ id: "subscription_login.code_copied", defaultMessage: "Code copied" })

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    const value = code.replace(/\s+/g, "") // a code copied with a line break or space is still the code
    if (value.length < 4 || sending) return
    setSending(true)
    sendSignInCode(provider, value).then(onView, onError).finally(() => setSending(false))
  }

  return (
    <div className="flex flex-col gap-4">
      {deviceCode && (
        <div className="flex flex-col gap-1.5">
          <p className="text-sm">{intl.formatMessage({ id: "subscription_login.enter_code", defaultMessage: "Enter this code on the sign-in page:" })}</p>
          <div className="flex items-center justify-between gap-2 rounded-lg bg-glass-chip py-2 pl-4 pr-2">
            <code className="select-all font-mono text-xl tracking-widest text-ink" data-testid="subscription-login-code">{deviceCode}</code>
            <Button variant="ghost" size="icon-sm" aria-label={intl.formatMessage({ id: "subscription_login.copy_code", defaultMessage: "Copy code" })}
              onClick={() => copy(deviceCode, codeCopied)}>
              <Copy className="size-4" aria-hidden />
            </Button>
          </div>
        </div>
      )}
      <div className="flex flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <Button asChild>
            <a href={url} target="_blank" rel="noopener noreferrer" onClick={() => { if (deviceCode) copy(deviceCode, codeCopied) }}>
              <ExternalLink className="size-4" aria-hidden />
              {deviceCode
                ? intl.formatMessage({ id: "subscription_login.copy_and_open", defaultMessage: "Copy code and open sign-in page" })
                : intl.formatMessage({ id: "subscription_login.open", defaultMessage: "Open sign-in page" })}
            </a>
          </Button>
          <Button variant="ghost" onClick={() => copy(url, intl.formatMessage({ id: "subscription_login.link_copied", defaultMessage: "Link copied" }))}>
            {intl.formatMessage({ id: "subscription_login.copy_link", defaultMessage: "Copy link" })}
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">
          {intl.formatMessage({ id: "subscription_login.other_account", defaultMessage: "For a different account, open the copied link in a private window." })}
        </p>
      </div>
      {view.needs_code ? (
        <form onSubmit={submit} className="flex flex-col gap-1.5">
          <label htmlFor="subscription-login-paste" className="text-sm">
            {intl.formatMessage({ id: "subscription_login.paste", defaultMessage: "Then paste the code the page gives you:" })}
          </label>
          <div className="flex items-center gap-2">
            <Input id="subscription-login-paste" value={code} onChange={(event) => setCode(event.target.value)}
              autoComplete="off" spellCheck={false} className="min-w-0 flex-1 font-mono" />
            <Button type="submit" variant="outline" disabled={sending || code.replace(/\s+/g, "").length < 4}>
              {intl.formatMessage({ id: "subscription_login.finish", defaultMessage: "Finish" })}
            </Button>
          </div>
        </form>
      ) : (
        <Waiting>
          {deviceCode
            ? intl.formatMessage({ id: "subscription_login.waiting", defaultMessage: "Waiting for you to confirm on that page…" })
            : intl.formatMessage({ id: "subscription_login.checking", defaultMessage: "Checking your login…" })}
        </Waiting>
      )}
    </div>
  )
}
