"use client";
import { useState } from "react";
import { ArrowLeft } from "lucide-react";
import { useIntl } from "react-intl";
import { attachPostLabel, detachPostLabel } from "@/services/postLabels";
import { LabelPicker } from "@/components/labels/LabelPicker";
import type { PostLabel } from "@/types/postLabel";

/**
 * The card menu's tags view: the shared picker over a saved post, each tick
 * attached or detached at once; `onLabelsChange` hands the post's labels back
 * so the card repaints them.
 */
export function CardLabelsPanel({
  postId,
  current,
  onBack,
  onLabelsChange,
  blockWrite,
}: {
  postId: string;
  current: PostLabel[];
  onBack: () => void;
  onLabelsChange: (labels: PostLabel[]) => void;
  /** The plan gate: true (and the upgrade dialog) when writes are locked. */
  blockWrite: () => boolean;
}) {
  const intl = useIntl();
  const [onPost, setOnPost] = useState<PostLabel[]>(current);

  const toggle = async (label: PostLabel, on: boolean) => {
    const next = on ? await attachPostLabel(postId, label.id) : await detachPostLabel(postId, label.id);
    setOnPost(next);
    onLabelsChange(next);
  };

  return (
    <div data-testid="card-labels-panel" className="w-full space-y-2">
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          onClick={onBack}
          aria-label={intl.formatMessage({ id: "calendar.card_menu.back", defaultMessage: "Back" })}
          className="tap-target grid size-6 place-items-center text-foreground-tertiary pointer-coarse:size-9 hover:text-foreground"
        >
          <ArrowLeft className="size-3.5" />
        </button>
        <p className="text-sm font-semibold text-foreground">
          {intl.formatMessage({ id: "calendar.card_labels.title", defaultMessage: "Tags" })}
        </p>
      </div>
      <LabelPicker selectedIds={onPost.map((l) => l.id)} onToggle={toggle} blockWrite={blockWrite} />
    </div>
  );
}
