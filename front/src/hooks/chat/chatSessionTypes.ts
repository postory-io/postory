import type { ChatInputOptions } from "@/components/chat/ChatInput";
import type { PendingMessage } from "@/components/chat/MessageList";
import type { DropdownOption } from "@/types/reference";
import type { ConnectorDecision, ImageDefaults, ImageTurnRequest, ReplySendItem, SessionDetail, TurnIntent, VideoDefaults } from "@/types/session";
import type { StudioSurface } from "@/types/studio";
import type { TurnSlugs } from "./pendingTurn";

/** One send: the composer's text, photos and model, and what a button asked the turn for. */
export type ChatSendOptions = Pick<ChatInputOptions, "message" | "model" | "photos" | "attachedPosts" | "skills" | "elementItems" | "modelOnce" | "readyText"> & {
  intent?: TurnIntent;
  /** A first turn handed over by its page: the slugs its text names (`pendingTurn`), for its bubble alone. */
  slugs?: TurnSlugs;
  /** A button's turn: its text is the button's, never typed, so nothing is kept of it when another takes its bubble's place. */
  button?: boolean;
  /** With `intent: "archive_posts"`: the posts the archive-offer button archives. */
  postIds?: string[];
  /** With `intent: "archive_posts"` / `"reply_send"`: the offer the click spends. */
  offerId?: string;
  /** With `intent: "reply_send"`: the checked replies, edited text. */
  replies?: ReplySendItem[];
  /** With `intent: "connector_approval"`: the button pressed on that card. */
  connectorDecision?: ConnectorDecision;
  /** With a placing intent: the card's version tab account it acts on alone. */
  connectionIds?: string[];
  /** With `intent: "translate"`: the languages the Translate quick action picked. */
  translateLanguages?: DropdownOption[];
  /** With `intent: "generate_image"`: the image a card's press makes. */
  image?: ImageTurnRequest;
  /** Any other message: the composer's image settings (absent: the remembered model and shape). */
  imageDefaults?: ImageDefaults;
  /** Any other message: the composer's video settings (absent: the remembered ones). */
  videoDefaults?: VideoDefaults;
};

export interface UseChatSessionOptions {
  /**
   * The surface this page renders. A session belonging to the OTHER surface is
   * redirected to its canonical route instead of being rendered here: the two pages
   * differ in what they show (posts panel, publish, history), and a post project
   * rendered without its posts — or an assistant chat rendered with an empty posts
   * panel — is a broken page, not a variant.
   */
  expectedSurface: StudioSurface;
  /** Config to merge into every send (the composer's current state). */
  buildSendConfig?: () => Record<string, unknown>;
  /** Called after the agent finishes a turn, with the fresh session. */
  onTurnComplete?: (session: SessionDetail) => void;
  /** Another turn takes the place of a "Not sent." message the user wrote: its words and photos, to put back in the composer. */
  onFailedDisplaced?: (failed: PendingMessage) => void;
  /**
   * Poll a sent turn fast until its first status is on screen, then at the steady
   * cadence. Off: the steady cadence from the first poll on.
   */
  fastFirstStatus?: boolean;
  /**
   * The steady cadence asks the status to wait for the turn's end, so a finished
   * turn shows at once rather than on the next 2 s poll.
   * Off: a plain status read every 2 s.
   */
  waitForTurnEnd?: boolean;
}

export interface UseChatSessionResult {
  session: SessionDetail | null;
  setSession: React.Dispatch<React.SetStateAction<SessionDetail | null>>;
  isLoading: boolean;
  /** This load carries a page's first turn (a new chat); a host may say so on its loader. */
  isStartingTurn: boolean;
  notFound: boolean;
  error: string | null;
  pendingMessage: PendingMessage | null;
  isProcessing: boolean;
  /** The turn waits in the queue, not started yet. */
  isQueued: boolean;
  activeTaskId: string | null;
  showConnectModal: boolean;
  setShowConnectModal: React.Dispatch<React.SetStateAction<boolean>>;
  send: (options: ChatSendOptions) => Promise<void>;
  stop: () => Promise<void>;
  /** Stop was pressed and the turn has not closed yet (the composer reads "Stopping…"). */
  isStopping: boolean;
  retry: () => void;
  /** The failed bubble's Edit: removes it and returns it (its words and photos), or null. */
  discardFailed: () => PendingMessage | null;
  refresh: () => Promise<void>;
}
