"use client";

import { FormattedMessage, useIntl } from "react-intl";

import { NextStepLabel } from "@/components/billing/plans/NextStepLabel";
import { useBuyCredits } from "@/components/billing/BillingLimitProvider";
import { SharedSourceBlock } from "@/components/chat/SharedSourceBlock";
import { useCreditReturnPath } from "@/components/billing/CreditReturnScope";
import { usePaywallViewed } from "@/components/billing/usePaywallViewed";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { OthersChatUnsent } from "@/edition/foreignAccess";
import { useCreditCosts } from "@/hooks/useCreditCosts";
import { chatPriceOf } from "@/lib/chatPrices";
import type { SharedSource } from "@/types/session";

/**
 * The note an empty chat shows when its first message never ran.
 *
 * A credit-wall refusal (`reason === "plan_limit"`) offers the next step — Buy
 * credits, the same control as the chat's LimitNoticeBubble — while the balance
 * is under the price of a message on the chat's model (the live one, `GET /api/plans`): telling that user
 * only to "send it again" just hit the wall again.
 * Once the balance covers it the plain "send it again" reads right. An
 * unknown balance (usage not loaded, no provider) or price (the plans can't be
 * read) keeps the offer; while the price loads (up to 18 s of retries), a balance
 * above 0 is named neither enough nor short.
 * "Put it in the message box" (`onUseMessage`) puts the words in the composer.
 * A page or selection shared from Chrome with it (`source`) shows under the words:
 * the chat's first send carries it.
 */
export function UnsentMessageNotice({
  message,
  reason,
  isReadOnly,
  onUseMessage,
  later = false,
  source,
  model,
}: {
  message: string;
  /** The shared source the first send carries. */
  source?: SharedSource | null;
  reason?: "plan_limit" | null;
  isReadOnly: boolean;
  /** The model the composer sends with: its message's price. */
  model?: string | null;
  /** A later message the credit gate refused, under the transcript — not the chat's first. */
  later?: boolean;
  /** Puts the message in the composer; none in a read-only view. */
  onUseMessage?: () => void;
}) {
  const intl = useIntl();
  const { openBuyCredits } = useBuyCredits();
  const returnPath = useCreditReturnPath();
  const balance = useOptionalCalendarGate()?.creditBalance ?? null;
  const limited = reason === "plan_limit";
  const asks = limited && !isReadOnly;
  const costs = useCreditCosts(asks);
  const price = chatPriceOf(costs, model)?.message ?? null;
  const canPay =
    price === 0 || balance === "unlimited" || (typeof balance === "number" && price !== null && balance >= price);
  const pricing = asks && costs === undefined && typeof balance === "number" && balance > 0;
  const offerBuy = asks && !canPay;

  // One view per mount, once the balance and the price have loaded (or
  // the price can't be) — never at mount with a null balance.
  usePaywallViewed(
    offerBuy && balance !== null && costs !== undefined
      ? {
          surface: "chat_unsent_notice",
          product: "chat",
          cost_credits: price,
          balance_credits: typeof balance === "number" ? balance : null,
        }
      : null,
  );

  return (
    <div
      data-testid="chat-unsent-message"
      data-unsent-reason={reason ?? undefined}
      className="mx-auto mb-4 max-w-2xl rounded-xl border border-wait/40 bg-wait/[0.06] px-4 py-3 text-sm"
    >
      <p className="font-medium">
        {/* Credits are named only when the gate refused it (a structured
            fact), never for a message that simply never ran. */}
        {isReadOnly ? (
          <OthersChatUnsent limited={limited} />
        ) : pricing ? (
          <FormattedMessage id="chat.unsent.pricing" defaultMessage="Your message wasn't sent:" />
        ) : limited ? (
          offerBuy && later ? (
            <FormattedMessage
              id="chat.unsent.limit_later"
              defaultMessage="Your message wasn't sent — you didn't have enough credits. Once you do, send it again:"
            />
          ) : offerBuy ? (
            <FormattedMessage
              id="chat.unsent.limit"
              defaultMessage="Your first message wasn't sent — you didn't have enough credits. Once you do, send it again:"
            />
          ) : later ? (
            <FormattedMessage id="chat.unsent.plain_later" defaultMessage="Your message wasn't sent. Send it again:" />
          ) : (
            <FormattedMessage
              id="chat.unsent.plain"
              defaultMessage="Your first message wasn't sent. Send it again:"
            />
          )
        ) : (
          <FormattedMessage
            id="chat.unsent.plain"
            defaultMessage="Your first message wasn't sent. Send it again:"
          />
        )}
      </p>
      <p className="mt-1 line-clamp-4 break-words text-muted-foreground">“{message}”</p>
      {source && <SharedSourceBlock source={source} />}
      {(offerBuy || (onUseMessage && !isReadOnly)) && (
        <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1">
          {offerBuy && (
            <button
              type="button"
              data-testid="chat-unsent-buy-credits"
              onClick={() =>
                openBuyCredits({
                  neededCredits:
                    price !== null && typeof balance === "number" ? Math.ceil(price - balance) : undefined,
                  returnPath,
                })
              }
              className="tap-target inline-flex w-fit items-center gap-1 text-sm font-medium text-spot-text hover:underline"
            >
              <NextStepLabel />
            </button>
          )}
          {onUseMessage && !isReadOnly && (
            <button
              type="button"
              data-testid="chat-unsent-use-message"
              onClick={onUseMessage}
              className="tap-target inline-flex w-fit items-center gap-1 text-sm font-medium text-spot-text hover:underline"
            >
              {intl.formatMessage({ id: "chat.unsent.use_message", defaultMessage: "Put it in the message box" })}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
