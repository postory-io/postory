"use client"

import * as React from "react"
import { useIntl } from "react-intl"
import { useAccessState } from "@/hooks/useAccessState"
import { toast } from "sonner"
import { cn } from "@/lib/utils"
import { videoDefaults } from "@/lib/aiVideoMemory"
import { useUnsentDraft, type UnsentComposer } from "@/hooks/chat/useUnsentDraft"
import { useIsMobile } from "@/hooks/useIsMobile"
import { TrialNote, useTrialImageCap } from "@/components/billing/plans/TrialNote"
import { ExampleVideoCost } from "./videoMode/ExampleVideoCost"
import { StudioFormatRow } from "./composer/StudioFormatRow"
import { ComposerImageControls } from "./imageMode/ComposerImageControls"
import { useComposerToolConnectors } from "./composer/composerToolConnectors"
// A failed submit's toast is worded by the refusal's code (chatSendError.ts).
import { chatSendErrorMessage, isShownInChat } from "./chatSendError"
import { chatMessageTooLongText, isChatMessageTooLong } from "./chatMessageLimit"

import { useToastReserve } from "./useToastReserve"
import { QuickActionsBar } from "./QuickActionsBar"
import { QuickActionsDrawer } from "./QuickActionsDrawer"
import { aiImageCheckingText, aiImageTooManyText } from "@/components/media/aiImageText"
import { aiImagePrice, DEFAULT_MAX_PHOTOS, knownFreeImageTurn } from "@/components/media/useAiImageForm"
import { imageTurnRefusalText } from "@/components/media/imageTurnRefusal"
import { useSubscriptionNameOf } from "@/hooks/useLocalAiProviders"
import type { ElementFile, Element } from "@/types/elements"
import type { DropdownOption } from "@/types/reference"
import type { ImageTurnRequest } from "@/types/session"
import { getQuickActionsForMode } from "@/config/quickActions"
import type { ChatInputOptions, ChatInputProps } from "./ChatInput.types"
export type { ChatInputOptions, ChatInputProps } from "./ChatInput.types"
import { SimpleInput, FullInput } from "./ChatInputVariants"
import { ChatInputSkeleton } from "./ChatInputSkeleton"
import { useChatQuickActions } from "./useChatQuickActions"
import { useChatTextareaAutosize } from "./useChatTextareaAutosize"
import { AttachButton } from "./attachments/AttachButton"
import { AttachedPostStrip } from "./attachments/AttachedPostTile"
import { AttachmentStrip } from "./attachments/AttachmentStrip"
import { useChatPosts } from "./attachments/ChatPostsContext"
import { useAttachmentDrop } from "./attachments/useAttachmentDrop"
import { usePastedPostLink } from "./attachments/usePastedPostLink"
import { NO_ATTACHMENTS } from "./attachments/useChatAttachments"
import { GLASS_BOX } from "./composer/glass"
import { composerTurnFor, type ComposerTurn, type VideoReplace } from "./imageMode/useComposerImageSettings"
import { HeldImageChip, settingsAt, withChangedSettings } from "./imageMode/HeldImageChip"
import { ImageAskChip } from "./imageMode/ImageAskChip"
import { ComposerVideoControls } from "./videoMode/ComposerVideoControls"
import { useComposerVideoSettings } from "./videoMode/useComposerVideoSettings"
import { elementTiles, referenceCount } from "@/components/elements/elementReferences"
import { removeElementSlug } from "@/components/elements/elementTokens"
import { useElementImages } from "@/components/elements/useElementImages"
import { useComposerElements } from "@/components/elements/useComposerElements"
import { SkillSlashMenu } from "@/components/skills/SkillSlashMenu"
import { ConnectorMenu, useComposerConnectors, type MentionFile } from "@/components/toolConnectors/ConnectorMenu"
import { stripNumbers } from "@/components/chat/attachments/AttachmentStrip"
import { chatFileKind, chatFileName } from "@/components/chat/attachments/chatPhotoLabel"
import { useComposerChatFiles } from "@/components/chat/composer/composerChatFiles"
import { choiceFor, takesEndFrame } from "@/components/media/useAiVideoForm"
import { useComposerSkills } from "@/components/skills/useComposerSkills"
import { chatMaxChars } from "./quickActions/lengthOptions"
import { recreateText } from "./quickActions/recreateText"

// Dynamic placeholders based on selected mode slug
type Message = { id: string; defaultMessage: string }
const DEFAULT_PLACEHOLDER: Message = { id: "chat.input.placeholder_default", defaultMessage: "How can I help you today?" }

const PLACEHOLDERS_BY_MODE: Record<string, { mobile: Message; desktop: Message }> = {
  auto: {
    mobile: { id: "chat.input.placeholder_auto_mobile", defaultMessage: "Write, paste, link — or just hit send" },
    desktop: { id: "chat.input.placeholder_auto_desktop", defaultMessage: "Describe your idea, paste some text, add a link, or just hit send" },
  },
  assistant: {
    mobile: { id: "chat.input.placeholder_assistant_mobile", defaultMessage: "What's going on with your account?" },
    desktop: { id: "chat.input.placeholder_assistant_desktop", defaultMessage: "Describe what's happening with your account…" },
  },
}

/** What a send took from the strip, put back when it fails. */
type SentFiles = Pick<ChatInputOptions, "photos" | "attachedPosts">

/** No composer named, or a read-only one: nothing kept, nothing put back. */
const NO_UNSENT: UnsentComposer = { key: null }

export function ChatInput({
  state,
  actions,
  referenceData,
  isLoadingRefs,
  canSubmit,
  onSubmit,
  placeholder: hostPlaceholder,
  className,
  simple = false,
  isLoading = false,
  rows = 2,
  value,
  onValueChange,
  modeSlug,
  header,
  onStop,
  isStopping = false,
  recreateTarget,
  connectors,
  formatFields,
  requireMessage = false,
  footer,
  hideModelDropdown = false,
  bare = false,
  attachments = NO_ATTACHMENTS,
  imageSettings,
  videoSettings: hostVideoSettings,
  hideQuickActions = false,
  sendBlockedReason = null,
  unsent = NO_UNSENT,
  media,
  sendLabel,
}: ChatInputProps) {
  const intl = useIntl()
  const subscriptionNameOf = useSubscriptionNameOf()
  const placeholder = hostPlaceholder ?? intl.formatMessage(DEFAULT_PLACEHOLDER)

  // Support controlled message state
  const isControlled = value !== undefined
  const message = isControlled ? value : state.message
  const setMessage = isControlled ? onValueChange! : actions.setMessage
  const resetUncontrolledMessage = actions.resetMessage
  const resetMessage = React.useCallback(() => {
    if (isControlled) onValueChange!("")
    else resetUncontrolledMessage()
  }, [isControlled, onValueChange, resetUncontrolledMessage])

  const textareaRef = React.useRef<HTMLTextAreaElement>(null)

  const { resetSimpleDropdowns, isReadyText, ...quickActions } = useChatQuickActions(message, setMessage)

  const isMobile = useIsMobile()

  // Get the slug for the selected mode (for placeholder)
  const selectedModeSlug = state.selectedMode?.slug ?? null

  // View mode writes and looks around in here; Send asks for a plan and keeps the words.
  const { isReadOnly, planFirst } = useAccessState()
  // A placeholder passed in by the host is a deliberate override (the Studio
  // source cards each have their own), so it beats the mode default.
  const dynamicPlaceholder = hostPlaceholder !== undefined
    ? hostPlaceholder
    : selectedModeSlug && PLACEHOLDERS_BY_MODE[selectedModeSlug]
      ? intl.formatMessage(PLACEHOLDERS_BY_MODE[selectedModeSlug][isMobile ? "mobile" : "desktop"])
      : placeholder

  const lockModel = hideModelDropdown
  const effectiveModel = state.selectedModel
  const effectiveConnectors = connectors
  // The Length menus offer only what the chat's accounts take.
  const maxChars = chatMaxChars(effectiveConnectors ?? [], state.selectedConnectionIds)

  // Skills: the `/` menu, the panel beside Send and the `/slug`s in the text —
  // in every composer with an agent run (none in the Formatter's or a bare one).
  // The elements: the `@` menu's first group, its panel section and the `@slug`s in the text, wherever skills are.
  const elements = useComposerElements(!footer && !bare, { message, setMessage })
  const skills = useComposerSkills(!footer && !bare, { message, setMessage }, elements.skillSlugs)
  /** Room for the skills an item's text brings (one already on the message brings no more). */
  const canAddItem = (item: Element) => elements.chosenIds.includes(item.id) || skills.canBring(item.text)
  const elementPanel = skills.enabled
    ? {
        items: elements.items,
        isLoading: elements.isLoading,
        failed: elements.failed,
        onRetry: () => void elements.refresh(),
        chosenIds: elements.chosenIds,
        onToggle: (item: Element) => {
          if (!canAddItem(item)) return false
          elements.toggle(item)
          return true
        },
      }
    : undefined
  const skillPanel = skills.enabled
    ? {
        skills: skills.skills,
        isLoading: skills.isLoading,
        failed: skills.failed,
        onRetry: () => void skills.refresh(),
        chosenIds: skills.typed.map((s) => s.id),
        onToggle: skills.toggle,
        inChat: true,
      }
    : undefined
  // Connectors: where the page that owns the chat takes them, in every composer with an agent run.
  // As the elements: the `@` menu, the Connectors tab and the `@slug`s in the text — the text is the choice.
  const chatToolConnectors = useComposerToolConnectors()
  const connectorsOn = skills.enabled && !!chatToolConnectors
  const toolConnectorMenu = useComposerConnectors(connectorsOn && chatToolConnectors?.available === true, { message, setMessage })
  const toolConnectorPanel = connectorsOn ? toolConnectorMenu.panel : undefined
  const skillSlugs = skills.enabled ? skills.slugs : undefined
  const elementSlugs = skills.enabled ? elements.slugs : undefined
  const connectorSlugs = toolConnectorPanel?.available ? toolConnectorMenu.slugs : undefined
  // The chat's numbered files: a new tile shows the number the send gives it ("Photo 5"); outside a chat
  // (the start page) the first message's files number from 1. The `@` menu offers them, then the chat's own.
  const chatFiles = useComposerChatFiles()
  const nextN = chatFiles ? chatFiles.nextN : 1
  const tileNumbers = React.useMemo(() => stripNumbers(attachments.items, nextN), [attachments.items, nextN])
  const mentionFiles = React.useMemo<MentionFile[]>(() => {
    const own = attachments.items.flatMap((item): MentionFile[] => {
      const n = tileNumbers.get(item.key)
      if (!n) return []
      const kind = chatFileKind({ video: item.video || item.photo?.video, audio: item.audio || item.photo?.audio })
      return [{ key: item.key, n, kind, name: chatFileName(kind, n, intl), url: kind === "photo" ? item.previewUrl : null, inMessage: true }]
    })
    const inStrip = new Set(own.map((f) => f.n))
    const earlier = (chatFiles?.files ?? []).flatMap((photo): MentionFile[] => {
      if (!photo.n || inStrip.has(photo.n)) return []
      const kind = chatFileKind(photo)
      return [{ key: photo.id, n: photo.n, kind, name: chatFileName(kind, photo.n, intl), url: kind === "photo" ? photo.url : null, inMessage: false }]
    })
    return [...own, ...earlier]
  }, [attachments.items, tileNumbers, chatFiles, intl])
  // A chat file deleted while its tile is in the message (the Media tab's or a card's Delete): the tile goes too —
  // only one the chat held and holds no more, never a new upload (a dead "Photo 3" chip stayed).
  const liveFileIds = React.useMemo(() => (chatFiles ? new Set(chatFiles.files.map((p) => p.id)) : null), [chatFiles])
  const shownFileIds = React.useRef<Set<string> | null>(null)
  const removeTile = attachments.remove
  React.useEffect(() => {
    const before = shownFileIds.current
    shownFileIds.current = liveFileIds
    if (!before || !liveFileIds) return
    attachments.items
      .filter((item) => item.kept && item.photo && before.has(item.photo.id) && !liveFileIds.has(item.photo.id))
      .forEach((item) => removeTile(item.key))
  }, [liveFileIds, attachments.items, removeTile])

  const chatPhotos = useChatPosts()?.photos
  /** Why a card's image turn takes more photos than its model, its prompt's elements pictures counted; null when it fits. */
  const tooManyReferences = (turn: ImageTurnRequest, images: ElementFile[]) => {
    const max = imageSettings?.models?.models.find((m) => m.id === turn.model)?.max_references ?? DEFAULT_MAX_PHOTOS
    const own = turn.references.map((ref) => ({ kind: ref.kind, url: chatPhotos?.find((photo) => photo.id === ref.id)?.url }))
    const count = referenceCount(own, images)
    return count > max ? aiImageTooManyText(count, max, intl) : null
  }

  // Photos. A message of photos alone is a message; Send waits while one uploads.
  const photosOn = attachments.enabled
  // A pasted link to the user's own post becomes its tile; a message with posts waits for words saying what to do.
  const posts = attachments.posts
  const withPosts = posts.items.length > 0
  const onPastedText = usePastedPostLink(posts, message, setMessage, chatFiles ? "chat" : "home")
  const drop = useAttachmentDrop(attachments.addFiles, photosOn, onPastedText)
  // The video settings a message carries: where the image pill is, a Video pill beside it.
  // Off with the image's (an unverified user, whom the video models refuse too).
  const ownVideoSettings = useComposerVideoSettings(!hostVideoSettings && attachments.enabled && !!imageSettings && imageSettings.enabled !== false)
  const videoSettings = hostVideoSettings ?? ownVideoSettings
  // A video model picked: the + says what files do for it, the box says to name them by number.
  const videoModel = videoSettings.value ? videoSettings.model : null
  const attachHint = React.useMemo(() => {
    if (!videoModel || withPosts) return undefined
    const parts = [
      intl.formatMessage({ id: "chat.video_attach_hint.start", defaultMessage: "a start frame" }),
      ...(takesEndFrame(videoModel) ? [intl.formatMessage({ id: "chat.video_attach_hint.end", defaultMessage: "an end frame" })] : []),
      ...(videoModel.takes_reference_photos ? [intl.formatMessage({ id: "chat.video_attach_hint.photos", defaultMessage: "photos of a character or product" })] : []),
      ...(videoModel.takes_reference_video ? [intl.formatMessage({ id: "chat.video_attach_hint.video", defaultMessage: "a video whose motion to follow" })] : []),
      ...(videoModel.takes_reference_audio ? [intl.formatMessage({ id: "chat.video_attach_hint.audio", defaultMessage: "music (MP3 or WAV)" })] : []),
    ]
    return intl.formatMessage(
      { id: "chat.video_attach_hint", defaultMessage: "For {model}: {parts}. Say in your words which file is which." },
      { model: videoModel.label, parts: intl.formatList(parts, { type: "disjunction" }) },
    )
  }, [videoModel, withPosts, intl])
  const hasContent = !!message.trim() || attachments.hasPhotos || attachments.hasDocuments
  // Only failed tiles and no words: the user meant to send photos, so Send waits
  // (no empty Studio Recreate) until a photo is ready, a tile removed or words typed.
  const failedOnly = attachments.items.length > 0 && !hasContent && !attachments.isUploading
  const translateOn = quickActions.selectedTranslations.length > 0
  // A card's held turn (an image one as the chip shows it), and the settings when it was put here (a change since wins).
  const [heldFill, setHeldFill] = React.useState<{ held: ComposerTurn; at: ReturnType<typeof settingsAt> } | null>(null)
  const heldRequest = heldFill?.held.turn ? withChangedSettings(heldFill.held.turn, heldFill.at, imageSettings) : null
  const heldEdited = message.trim() !== heldFill?.held.text.trim()
  useUnsentDraft(unsent, { message, setMessage, held: !!heldFill && !heldEdited })
  // Its prompt's elements pictures are references too: the price with photos, and the model's limit counts them.
  const elementImages = useElementImages(heldRequest && !heldEdited ? heldRequest.prompt : message, elements)
  const heldAsIs = !!heldRequest && !!composerTurnFor(heldFill?.held ?? null, message, attachments.items.flatMap((i) => i.photo?.id ?? []))
  const imagePricing = { referencesReady: !elementImages.checking && !elementImages.unknown, elementPhotos: elementImages.images.length > 0 }
  const directImage = heldAsIs && !translateOn && skills.typed.length === 0
    && knownFreeImageTurn(imageSettings?.models, heldRequest, imagePricing)
  const hostHeld = !!sendBlockedReason && !directImage && !isReadOnly
  const heldChecking = heldAsIs && elementImages.checking
  const heldRefusal = heldAsIs && heldRequest && elementImages.images.length > 0 ? tooManyReferences(heldRequest, elementImages.images) : null
  const heldNotice = heldChecking ? aiImageCheckingText(intl) : heldRefusal
  // Over the server's length limit: held here with the reason, never sent to be refused.
  // An agent turn's limit; a host with its own footer (the Formatter) sends elsewhere, with its own.
  const messageLimited = !footer
  const tooLong = messageLimited && isChatMessageTooLong(message)
  const postsNeedWords = withPosts && !message.trim()
  const postsNotice = postsNeedWords ? intl.formatMessage({ id: "chat.attach.post_needs_words", defaultMessage: "Say what to do with the post" }) : null
  const tooLongNotice = tooLong ? chatMessageTooLongText(intl.formatMessage) : null
  const sendHeld = attachments.isUploading || (failedOnly && !translateOn) || hostHeld || tooLong || postsNeedWords || !!heldNotice
  // An empty Send sends nothing: a Recreate is its own button, which says so in the box first.
  const nothingToSend = !hasContent && !translateOn
  const effectiveCanSubmit = (requireMessage ? canSubmit && hasContent : canSubmit) && !sendHeld
  // An image put here to edit (a result's Edit, a post card's Edit with AI): the words are the change.
  const imagePlaceholder = attachments.items.some((item) => item.edit)
    ? intl.formatMessage({ id: "chat.image_mode.placeholder_edit", defaultMessage: "What should change?" })
    : withPosts
    ? intl.formatMessage({ id: "chat.attach.post_placeholder", defaultMessage: "Say what to do with this post: rewrite it, make an image, schedule it…" })
    : videoSettings.changer
    ? intl.formatMessage({ id: "chat.video_mode.placeholder_change", defaultMessage: "Say what to change in the video — e.g. “make the flowers sunflowers”" })
    : videoSettings.upscaler
    ? intl.formatMessage({ id: "chat.video_mode.placeholder_upscale", defaultMessage: "Attach a video and ask to upscale it" })
    // The video model kept as theirs (`lib/savedModels`) is there for every message, a post's too.
    : videoModel && (videoSettings.pickedHere || videoSettings.held) && attachments.items.length === 0
    ? intl.formatMessage({ id: "create_in_chat.placeholder_video", defaultMessage: "Describe the video: what happens, the style, the mood…" })
    : videoModel && (videoSettings.pickedHere || videoSettings.held)
    ? intl.formatMessage({ id: "chat.video_mode.placeholder", defaultMessage: "Describe the video — name each file's part, e.g. “start on Photo 1, music from Audio 2”" })
    : null


  /** The photos for this send, the strip emptied; null when the send must wait or cannot carry them. */
  const takePhotos = (intent: ChatInputOptions["intent"]): SentFiles | null => {
    if (attachments.isUploading || (failedOnly && !intent)) return null
    if (intent && withPosts) {
      toast(intl.formatMessage({ id: "chat.attach.post_not_with_translate", defaultMessage: "A post can't be sent with Translate. Ask for the language in your words." }))
      return null
    }
    if (intent && (attachments.hasPhotos || attachments.hasDocuments)) {
      // A button's request takes no photos nor documents (the server refuses the pair).
      toast(intl.formatMessage({ id: "chat.attach.not_with_translate", defaultMessage: "Files can't be sent with Translate. Send them on their own." }))
      return null
    }
    const photos = attachments.takeForSend()
    const attachedPosts = posts.takeForSend()
    return { ...(photos.length ? { photos } : {}), ...(attachedPosts.length ? { attachedPosts } : {}) }
  }
  /** A send that did not go out: its photos and posts in the strip again. */
  const putBack = (files: SentFiles, editPhotoId: string | null) => {
    attachments.restore(files.photos ?? [], editPhotoId)
    posts.restore(files.attachedPosts ?? [])
  }

  // A post video's Edit: its post and video, which the new clip replaces — kept while the box
  // holds its words (edited too: a redo with tweaks), gone when the box empties or another card fills it.
  const heldReplace = React.useRef<VideoReplace | null>(null)
  /** The Video pill's model was set by Make a video (the catalogue's default), not by the user's pick nor yet sent. */
  const videoPickedByFill = React.useRef(false)
  const videoDefaultsFor = (): Pick<ChatInputOptions, "videoDefaults"> => {
    // Sent once, the pick has served a message (a refusal's "Draw the start frame first" goes on with it).
    videoPickedByFill.current = false
    const replace = heldReplace.current
    // An example's hold: its settings, never the remembered pick (`{}`: none for this chat).
    const held = videoSettings.heldDefaults()
    if (held) return { videoDefaults: replace ? { ...held, replacePostId: replace.sessionPostId, replaceMediaId: replace.mediaId } : held }
    return replace ? { videoDefaults: { ...videoDefaults(), replacePostId: replace.sessionPostId, replaceMediaId: replace.mediaId } } : {}
  }

  /** The image settings a message carries: an image it asks for is drawn with them; an edit's photo still in the strip is what it changes. */
  const imageDefaultsFor = (photos: Pick<ChatInputOptions, "photos">, editPhotoId: string | null): Pick<ChatInputOptions, "imageDefaults"> => {
    if (!imageSettings) return {}
    // A post card's Edit with AI names the post's media it is to take the place of.
    const replaces = imageSettings.request?.editing ? imageSettings.request.replaceMediaId : null
    const edit = editPhotoId && photos.photos?.some((photo) => photo.id === editPhotoId)
      ? { editPhotoId, ...(replaces ? { replaceMediaId: replaces } : {}) }
      : {}
    return { imageDefaults: { ...imageSettings.defaults(!!photos.photos?.some((photo) => !photo.document)), ...edit } }
  }

  // A card's image turn left here with its words (Regenerate): taken by the send that
  // carries them unchanged, dropped when the field is cleared or another card fills it.
  const heldTurn = React.useRef<ComposerTurn | null>(null)
  const heldAt = React.useRef<ReturnType<typeof settingsAt>>(null)
  const hold = (turn: ComposerTurn | null) => {
    heldTurn.current = turn
    heldAt.current = settingsAt(turn?.turn, imageSettings)
    setHeldFill(turn ? { held: turn, at: heldAt.current } : null)
  }
  React.useEffect(() => {
    if (message.trim()) return
    heldTurn.current = null
    heldReplace.current = null
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the box emptied: its held turn goes with it
    setHeldFill(null)
  }, [message])
  /** This send's card turn (none once edited, or `plain`: a Translate or skills send), taken; `back` puts it back when the send fails. */
  const takeTurn = (savedMessage: string, photos: Pick<ChatInputOptions, "photos">, plain: boolean) => {
    const held = heldTurn.current
    heldTurn.current = null
    const kept = plain ? null : composerTurnFor(held, savedMessage, (photos.photos ?? []).map((p) => p.id))
    // "Recreate with <model>" runs on that model once, its words edited too; the chat's model stays.
    const oneOff = held?.recreate?.model
    const send: Pick<ChatInputOptions, "imageTurn" | "recreateTurn" | "modelOnce"> = {
      ...(kept?.turn
        ? { imageTurn: withChangedSettings(kept.turn, heldAt.current, imageSettings) }
        : kept?.recreate ? { recreateTurn: kept.recreate } : {}),
      ...(oneOff && !kept?.turn ? { modelOnce: true } : {}),
    }
    const chatModel = oneOff && !kept?.turn ? oneOff : effectiveModel
    // Edited, the words go as a message — still drawn with the card's model and tier (its chip's price) unless
    // the user picked others since (an edited Regenerate of a Grok image ran on the default model).
    const edited = !plain && !kept && held?.turn ? withChangedSettings(held.turn, heldAt.current, imageSettings) : null
    const model = edited
      ? { model: edited.model, ...(edited.resolution ? { resolution: edited.resolution } : {}), ...(edited.replaceMediaId ? { replaceMediaId: edited.replaceMediaId } : {}), ...(edited.versionOf ? { versionOf: edited.versionOf } : {}) }
      : null
    const at = heldAt.current
    setHeldFill(null)
    return { send, model, chatModel, back: () => { if (held) { heldTurn.current = held; heldAt.current = at; setHeldFill({ held, at }) } } }
  }

  /** A message's image settings with an edited card turn's model, tier and the image it replaces or is a version of (``takeTurn``'s ``model``). */
  const withHeldModel = (defaults: Pick<ChatInputOptions, "imageDefaults">, model: { model: string; resolution?: string; replaceMediaId?: string; versionOf?: string } | null) =>
    model && defaults.imageDefaults ? { imageDefaults: { ...defaults.imageDefaults, ...model } } : defaults

  /** A send the parent refused before sending (its own toast said why): the box as it was, no skill marked used. */
  const keepUnsent = (savedMessage: string, photos: SentFiles, editPhotoId: string | null, back: () => void) => {
    setMessage(savedMessage)
    putBack(photos, editPhotoId)
    back()
  }

  /** A send the chat already shows as "Not sent." (Try again, Edit): nothing comes back here, nothing is toasted. */
  const sendFailed = (err: unknown, savedMessage: string, photos: SentFiles, editPhotoId: string | null, held: ReturnType<typeof takeTurn>) => {
    if (isShownInChat(err)) return
    setMessage(savedMessage)
    putBack(photos, editPhotoId)
    held.back()
    // A card's image turn is refused by the image's own codes (a photo gone, too many for the model).
    const line = held.send.imageTurn ? imageTurnRefusalText(err, intl, held.send.imageTurn.model, subscriptionNameOf(held.send.imageTurn.model)) : chatSendErrorMessage(err, intl.formatMessage)
    if (line) toast(line)
  }

  const handleSubmit = async () => {
    if (!onSubmit) return
    // Guarded here as well as on the button because Enter never touches the button's disabled state.
    if (hostHeld || tooLong || postsNeedWords || heldNotice) return
    if (simple && nothingToSend) return
    if (planFirst()) return
    if (skills.refuseOverflow()) return

    // The Translate chip still on at send is the quick action's request: the
    // server adds the copies from these languages, never from the sentence's
    // words. Read before the dropdowns reset.
    const translate: Pick<ChatInputOptions, "intent" | "translateLanguages"> =
      quickActions.selectedTranslations.length > 0 ? { intent: "translate", translateLanguages: quickActions.selectedTranslations } : {}

    if (simple) {
      const editPhotoId = attachments.editPhotoId
      const photos = takePhotos(translate.intent)
      if (!photos) return
      const ready = isReadyText(message) ? { readyText: true } : {}
      resetSimpleDropdowns()
      const savedMessage = message
      const turn = skills.take()
      const named = elements.chosen
      const held = takeTurn(savedMessage, photos, Boolean(translate.intent || turn.skills?.length || photos.attachedPosts))
      resetMessage()
      try {
        const sent = await onSubmit({
          message: savedMessage.trim(),
          mode: state.selectedMode ?? { slug: "", name: "" },
          postType: state.selectedPostType,
          charLimit: state.selectedLength ? parseInt(state.selectedLength) : null,
          model: held.chatModel,
          languages: state.selectedLanguages,
          socialConnectionId: state.selectedConnectionId ?? undefined,
          socialConnectionIds: state.selectedConnectionIds,
          ...translate,
          ...ready,
          ...photos,
          ...withHeldModel(imageDefaultsFor(photos, editPhotoId), held.model),
          ...videoDefaultsFor(),
          ...(turn.skills ? { skills: turn.skills } : {}),
          ...(named.length ? { elementItems: named } : {}),
          ...held.send,
          ...(held.send.imageTurn ? { imagePricing } : {}),
        })
        if (sent === false) return keepUnsent(savedMessage, photos, editPhotoId, held.back)
        skills.markUsed(turn.skills?.map((s) => s.id) ?? [])
        elements.markUsed(named.map((item) => item.id))
      } catch (err) {
        sendFailed(err, savedMessage, photos, editPhotoId, held)
      }
    } else if (effectiveCanSubmit && state.selectedMode && effectiveModel) {
      const editPhotoId = attachments.editPhotoId
      const photos = takePhotos(translate.intent)
      if (!photos) return
      const savedMessage = message
      const turn = skills.take()
      const named = elements.chosen
      const held = takeTurn(savedMessage, photos, Boolean(translate.intent || turn.skills?.length || photos.attachedPosts))
      resetMessage()
      try {
        const sent = await onSubmit({
          message: savedMessage.trim(),
          mode: state.selectedMode,
          postType: state.selectedPostType,
          charLimit: state.selectedLength ? parseInt(state.selectedLength) : null,
          model: held.chatModel,
          languages: state.selectedLanguages,
          socialConnectionId: state.selectedConnectionId ?? undefined,
          socialConnectionIds: state.selectedConnectionIds,
          ...translate,
          ...photos,
          ...withHeldModel(imageDefaultsFor(photos, editPhotoId), held.model),
          ...videoDefaultsFor(),
          ...(turn.skills ? { skills: turn.skills } : {}),
          ...(named.length ? { elementItems: named } : {}),
          ...held.send,
          ...(held.send.imageTurn ? { imagePricing } : {}),
        })
        if (sent === false) return keepUnsent(savedMessage, photos, editPhotoId, held.back)
        skills.markUsed(turn.skills?.map((s) => s.id) ?? [])
        elements.markUsed(named.map((item) => item.id))
      } catch (err) {
        sendFailed(err, savedMessage, photos, editPhotoId, held)
      }
    }
  }

  // Recreate… and Recreate with… put their words in the box (focused), never send: sent
  // unchanged they are that Recreate (intent "recreate"); edited, a message; cleared, nothing.
  // Words already typed stay, under them. A model picked here is the user's,
  // for this turn alone: the chat's model chip stays as it was.
  const fillRecreate = (model: DropdownOption | null) => {
    if (!recreateTarget) return
    resetSimpleDropdowns()
    const several = (recreateTarget.postNumbers?.length ?? 0) > 1
    const text = recreateText(intl.formatMessage, several ? recreateTarget.postNumbers! : recreateTarget.postNumber, model?.name)
    putInBox(text, { text, photoIds: [], recreate: {
      postId: several ? null : recreateTarget.postId, ...(several ? { several: true } : {}),
      ...(model ? { model: { ...model, picked: true } } : {}),
    } })
  }
  const handleRegenerate = () => fillRecreate(null)
  const handleRegenerateWithModel = (model: DropdownOption) => fillRecreate(model)

  /** Words into the box with the turn they stand for: a Recreate's keep what was typed, under them; the caret at the end. */
  const putInBox = (text: string, turn: ComposerTurn | null) => {
    const typed = message.trim()
    const next = turn?.recreate && typed && typed !== text ? `${text}\n${typed}` : text
    hold(turn)
    setMessage(next)
    const box = rootRef.current?.querySelector<HTMLTextAreaElement>("[data-testid=chat-composer]")
    box?.focus()
    // After the controlled value lands, so the caret goes past the new words — and after
    // the menu it came from (a card's Recreate…) has handed the focus back to its button.
    window.setTimeout(() => {
      box?.focus()
      box?.setSelectionRange(next.length, next.length)
    }, 0)
  }

  // A card put something here (a result's Edit, a post card's buttons): its photo into
  // the strip, its words into the box, and the focus here, once per request.
  const rootRef = React.useRef<HTMLDivElement>(null)
  useToastReserve(rootRef)
  const imageRequest = imageSettings?.request
  const seenImageRequest = React.useRef(imageRequest?.nonce ?? 0)
  const { addExisting, addFiles, addFromLibrary, remove: removeAttachment, items: attachmentItems, takeForSend } = attachments
  const videoExample = imageRequest?.exampleFiles && (imageRequest.example?.videoTool || imageRequest.example?.video)
  // A phone can hide the chosen model beyond the tools row. Keep the text focus while revealing it.
  const exampleControl = videoExample ? "chat-video-mode" : imageRequest?.example?.image ? "chat-image-mode" : null
  const exampleNonce = imageRequest?.nonce
  React.useEffect(() => {
    if (!exampleControl) return
    const frame = requestAnimationFrame(() => {
      const button = rootRef.current?.querySelector<HTMLElement>(`[data-testid="${exampleControl}"]`)
      button?.scrollIntoView?.({ inline: "center", block: "nearest", behavior: "instant" })
    })
    return () => cancelAnimationFrame(frame)
  }, [exampleControl, exampleNonce, videoSettings.catalogue])

  const saveVideoSettings = videoSettings.save
  const pickVideoChanger = videoSettings.pickChanger
  const clearVideoSettings = videoSettings.clear
  const holdVideoSettings = videoSettings.hold
  const releaseVideoSettings = videoSettings.release
  // Another chat in this composer: an example's hold ends (the studio keeps the composer across chats).
  const scope = imageSettings?.scope ?? null
  const heldScope = React.useRef(scope)
  React.useEffect(() => {
    if (heldScope.current === scope) return
    heldScope.current = scope
    if (videoSettings.held) releaseVideoSettings()
  }, [scope, videoSettings.held, releaseVideoSettings])
  React.useEffect(() => {
    if (!imageRequest || imageRequest.nonce === seenImageRequest.current) return
    seenImageRequest.current = imageRequest.nonce
    const chatPhotos = imageRequest.photos.flatMap((p) => (p.kind === "chat_photo" ? [p.photo] : []))
    const library = imageRequest.photos.flatMap((p) => (p.kind === "library" ? [{ id: p.assetId, file_name: p.name, url: p.url ?? "" }] : []))
    const mark = { edit: imageRequest.editing }
    // Another card's fill: an earlier Edit's image (and its "What should change?") goes.
    if (!imageRequest.editing) attachmentItems.filter((item) => item.edit).forEach((item) => removeAttachment(item.key))
    // A chat video's Edit: the pill takes its settings, and the strip only its frames — the message's
    // photos are the start and end in order (what was there leaves the strip, its files kept).
    if (imageRequest.example) {
      // "Use this example": its Video settings (none for another kind) for this chat only, never remembered.
      holdVideoSettings(imageRequest.example.video, imageRequest.example.videoTool)
      videoPickedByFill.current = false
    } else if (imageRequest.video) {
      takeForSend()
      saveVideoSettings(imageRequest.video)
      videoPickedByFill.current = false
    } else if (imageRequest.videoChange) {
      // A video's Change: the pill takes a changer that takes the clip (the strip holds it); the words say what.
      pickVideoChanger(imageRequest.videoChange.seconds)
      videoPickedByFill.current = true
    } else if (imageRequest.videoOn && !videoSettings.value) {
      // An image's Make a video with no model picked: the default one, its own settings (the pill shows it).
      const model = videoSettings.catalogue?.models.find((m) => m.id === videoSettings.catalogue?.default_model)
      if (model) {
        saveVideoSettings({ model: model.id, choice: choiceFor(model, {}) })
        videoPickedByFill.current = true
      }
    } else if (!imageRequest.videoOn && videoPickedByFill.current && (imageRequest.text !== null || imageRequest.editing)) {
      // Another card's words after Make a video (Write a post, an image's Edit…): the model Make a video picked, never
      // the user, goes with it — the composer is out of AI Video mode. A photo only added keeps it.
      videoPickedByFill.current = false
      clearVideoSettings()
    }
    heldReplace.current = imageRequest.videoReplace
    if (chatPhotos.length) addExisting(chatPhotos, mark)
    if (library.length) addFromLibrary(library, mark)
    // A "Try Postory" step: the previous step's files go, its own come in as the user's own attachment.
    if (imageRequest.exampleFiles) {
      attachmentItems.filter((item) => item.fromExample).forEach((item) => removeAttachment(item.key))
      if (imageRequest.exampleFiles.length) addFiles(imageRequest.exampleFiles, { fromExample: true })
    }
    if (imageRequest.turn?.recreate && imageRequest.text) {
      putInBox(imageRequest.text, imageRequest.turn)
      return
    }
    hold(imageRequest.turn)
    if (imageRequest.text !== null) setMessage(imageRequest.text)
    const box = rootRef.current?.querySelector<HTMLTextAreaElement>("[data-testid=chat-composer]")
    box?.focus()
    if (box && imageRequest.text) box.setSelectionRange(imageRequest.text.length, imageRequest.text.length)
    // `putInBox` reads the words of the render that brought the request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [imageRequest, addExisting, addFiles, addFromLibrary, removeAttachment, attachmentItems, setMessage, takeForSend, saveVideoSettings, clearVideoSettings, holdVideoSettings, pickVideoChanger, videoSettings.value, videoSettings.catalogue])

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement | HTMLInputElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !isMobile) {
      e.preventDefault()
      handleSubmit()
    }
  }

  useChatTextareaAutosize(textareaRef, message)

  const handleSelectModel = React.useCallback((model: DropdownOption | null) => {
    actions.setSelectedModel(model)
  }, [actions])

  const [isQuickActionsDrawerOpen, setIsQuickActionsDrawerOpen] = React.useState(false)

  const handleQuickActionsMoreClick = React.useCallback(() => {
    setIsQuickActionsDrawerOpen(true)
  }, [])

  // Only a picked image model is weighed against the plan: nothing is asked of the server without one.
  const trialImageCap = useTrialImageCap(!!imageSettings?.model)

  if (isLoadingRefs || !referenceData) {
    return <ChatInputSkeleton simple={simple} footer={!!footer} rows={rows} className={className} />
  }

  // The setup controls: the account stack, the format and the model pill in every Studio
  // composer — a host that brings its own footer (the Formatter) or none (bare) has no agent run to
  // configure — and the image pill after them, where attaching is (none: the Formatter).
  const formatRow = footer || bare ? null : (
    <StudioFormatRow
      state={state} actions={actions} referenceData={referenceData} connectors={effectiveConnectors}
      formatFields={formatFields} disabled={isLoading}
    />
  )
  const imagePill = attachments.enabled && imageSettings
    ? <ComposerImageControls imageSettings={imageSettings} hasPhotos={attachments.hasPhotos} disabled={!photosOn} />
    : null
  // The Video pill beside the image's, where attaching is. Its window shows the
  // attached photos, in order, as the start and end frames.
  // The user's own pick or × in the pill: the model is theirs from then on, kept past other cards' words.
  const videoPillSettings = {
    ...videoSettings,
    save: (next: Parameters<typeof videoSettings.save>[0]) => { videoPickedByFill.current = false; videoSettings.save(next) },
    saveTool: (id: string) => { videoPickedByFill.current = false; videoSettings.saveTool(id) },
    clear: () => { videoPickedByFill.current = false; videoSettings.clear() },
  }
  // The Create window names one kind: the other kind's pill would read as a second, competing setting.
  const attachedVideoId = attachments.items.find((item) => (item.video || item.photo?.video) && item.status === "ready")?.photo?.id ?? null
  const photoCount = attachments.items.filter((item) => !item.video && !item.photo?.video && !item.photo?.audio && !item.document && item.status !== "error").length
  const imagePrice = imageSettings?.model ? aiImagePrice(imageSettings.model, photoCount > 0 || elementImages.withPhotos, imageSettings.resolution) : null
  // In any chat the picked model goes with the message: one the trial never draws is said at the pick.
  const imagePastTrial = !!imagePill && !withPosts && media !== "video" && imagePrice !== null && trialImageCap !== null && imagePrice > trialImageCap
  // With a post attached the agent makes its image or video right on that post: no pill of a place or a kind of its own.
  const imageControls = withPosts ? null : imagePill && videoSettings.catalogue && media !== "image" ? (
    <>
      {media !== "video" && imagePill}
      <ComposerVideoControls
        settings={videoPillSettings}
        // A chat video or audio put back in the strip (a Change, a reference) is no photo.
        hasPhotos={photoCount > 0}
        videoId={attachedVideoId}
        onClear={videoPillSettings.clear}
        disabled={!photosOn}
      />
    </>
  ) : imagePill

  // The files of the items the text names, after the message's own: shown only, sent by their `@slug`;
  // a tile's × takes the `@slug` out of the text, and with it every tile of that item.
  const namedTiles = skills.enabled ? elementTiles(elements.chosen, attachments.items) : []
  const stripItems = namedTiles.length ? [...attachments.items, ...namedTiles] : attachments.items
  const removeStripTile = (key: string) => {
    const slug = namedTiles.find((tile) => tile.key === key)?.element?.slug
    if (slug) setMessage(removeElementSlug(message, slug))
    else attachments.remove(key)
  }
  // The attach tile and what is attached, one row of same-size tiles; with nothing attached the tile stands
  // beside the text, no taller than the two lines of a docked composer or a phone's.
  const attached = attachments.enabled && (stripItems.length > 0 || !!attachments.notice || withPosts || !!posts.notice)
  const attach = attachments.enabled ? (
    <div data-attach-row className={cn("flex min-w-0 flex-wrap gap-2", attached && "basis-full")}>
      <AttachButton
        hint={attachHint}
        onFiles={attachments.addFiles}
        onLibraryPick={attachments.addFromLibrary}
        libraryRoom={attachments.room}
        openSignal={attachments.sourceRequest}
        disabled={!photosOn}
        className={cn(!attached && (simple ? "size-12" : "size-12 sm:size-16"))}
      />
      <AttachedPostStrip posts={posts} />
      <AttachmentStrip items={stripItems} notice={attachments.notice} remove={removeStripTile} retry={attachments.retry} putPicture={attachments.putPicture} nextN={nextN} />
    </div>
  ) : null

  return (
    <div ref={rootRef} className={cn("w-full space-y-4", !simple && "max-w-4xl", className)}>
      {simple && !footer && !hideQuickActions && (
        <QuickActionsDrawer
          open={isQuickActionsDrawerOpen}
          onOpenChange={setIsQuickActionsDrawerOpen}
          actionIds={getQuickActionsForMode(modeSlug ?? null)}
          translations={referenceData.translations}
          isLoading={isLoading}
          onRegenerate={recreateTarget ? handleRegenerate : undefined}
          models={referenceData.aiModels}
          onRegenerateWithModel={recreateTarget ? handleRegenerateWithModel : undefined}
          {...quickActions}
          maxChars={maxChars}
        />
      )}

      <div
        {...drop.handlers}
        data-drop-active={drop.isDragging || undefined}
        className={cn(
          // The composer's glass box; a drag shows the drop rule instead.
          GLASS_BOX,
          "overflow-hidden transition-[border-color,box-shadow] focus-within:border-spot-text/40",
          drop.isDragging && "border-dashed border-spot-text bg-panel",
        )}
      >
        {header && (
          <div className="flex items-center gap-2 px-2 py-1.5 border-b border-glass-line">
            {header}
          </div>
        )}
        {videoExample && message.trim() && attachments.items.some((item) => item.fromExample) && (
          <ExampleVideoCost settings={videoSettings} videoId={attachedVideoId} photos={photoCount} />
        )}
        {!withPosts && (videoModel || videoSettings.changer || videoSettings.upscaler) && (
          <TrialNote kind="video" price={videoModel ? videoSettings.priceFor(photoCount > 0) : null} className="px-3 pt-2" />
        )}
        {(media === "image" || imagePastTrial) && (
          <TrialNote kind="image" price={imagePrice} className="px-3 pt-2" />
        )}
        {heldRequest && message.trim() && (
          <HeldImageChip
            turn={heldRequest}
            edited={heldEdited}
            elementPhotos={elementImages.withPhotos}
            checking={elementImages.checking}
            refusal={heldRefusal}
            imageSettings={imageSettings}
            onDrop={() => hold(null)}
          />
        )}
        {!heldFill?.held.turn && (
          <ImageAskChip imageSettings={imageSettings} message={message} editPhotoId={attachments.editPhotoId} hasPhotos={attachments.hasPhotos || elementImages.withPhotos || elementImages.checking} />
        )}
        {simple ? (
          <SimpleInput
            textareaRef={textareaRef}
            skillPanel={skillPanel}
            skillSlugs={skillSlugs}
            elementSlugs={elementSlugs}
            elementItems={skills.enabled ? elements.items : undefined}
            connectorSlugs={connectorSlugs}
            elementPanel={elementPanel}
            toolConnectorPanel={toolConnectorPanel}
            message={message}
            onMessageChange={setMessage}
            onKeyDown={handleKeyDown}
            onSubmit={handleSubmit}
            placeholder={imagePlaceholder ?? placeholder}
            isLoading={isLoading}
            onStop={onStop}
            isStopping={isStopping}
            formatRow={formatRow}
            attach={attach}
            imageControls={imageControls}
            attached={attached}
            sendBlocked={sendHeld || nothingToSend}
            sendTitle={(hostHeld ? sendBlockedReason : null) ?? tooLongNotice ?? postsNotice ?? heldNotice ?? undefined}
            limited={messageLimited}
            tooLongNotice={tooLongNotice}
          />
        ) : (
          <FullInput
            textareaRef={textareaRef}
            message={message}
            onMessageChange={setMessage}
            onKeyDown={handleKeyDown}
            onSubmit={handleSubmit}
            placeholder={imagePlaceholder ?? dynamicPlaceholder}
            rows={rows}
            canSubmit={effectiveCanSubmit}
            isLoading={isLoading}
            onStop={onStop}
            isStopping={isStopping}
            referenceData={referenceData}
            selectedModel={state.selectedModel}
            onSelectModel={handleSelectModel}
            skillPanel={skillPanel}
            skillSlugs={skillSlugs}
            elementSlugs={elementSlugs}
            elementItems={skills.enabled ? elements.items : undefined}
            connectorSlugs={connectorSlugs}
            elementPanel={elementPanel}
            toolConnectorPanel={toolConnectorPanel}
            hideModelDropdown={lockModel || bare || !!formatRow}
            formatRow={formatRow}
            attach={attach}
            imageControls={imageControls}
            attached={attached}
            sendTitle={(hostHeld ? sendBlockedReason : null) ?? tooLongNotice ?? postsNotice ?? heldNotice ?? undefined}
            sendLabel={sendLabel}
            limited={messageLimited}
            tooLongNotice={tooLongNotice}
          />
        )}

        {skills.enabled && (
          <SkillSlashMenu
            textareaRef={textareaRef}
            skills={skills.skills}
            chosenIds={skills.typed.map((s) => s.id)}
            onPick={skills.canAdd}
            onTextChange={setMessage}
          />
        )}
        {(toolConnectorPanel || skills.enabled) && (
          <ConnectorMenu
            textareaRef={textareaRef}
            choices={toolConnectorMenu.ready}
            panel={toolConnectorPanel}
            elements={skills.enabled ? elements.items : []}
            chosenElementIds={elements.chosenIds}
            onPickElement={canAddItem}
            files={skills.enabled ? mentionFiles : []}
            onTextChange={setMessage}
          />
        )}

        {/* Bottom bar - connected to input card */}
        {footer ? (
          <div className="border-t border-glass-line px-3 py-2">{footer}</div>
        ) : bare || hideQuickActions ? null : simple ? (
          <div className="border-t border-glass-line px-3 py-2">
            <QuickActionsBar
              modeSlug={modeSlug ?? null}
              translations={referenceData.translations}
              isLoading={isLoading}
              onRegenerate={recreateTarget ? handleRegenerate : undefined}
              models={referenceData.aiModels}
              onRegenerateWithModel={recreateTarget ? handleRegenerateWithModel : undefined}
              {...quickActions}
              maxChars={maxChars}
              onMoreButtonClick={handleQuickActionsMoreClick}
            />
          </div>
        ) : null}
      </div>
    </div>
  )
}
