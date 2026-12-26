"use client";

import { Copy, Pencil, Trash2 } from "lucide-react";
import { useIntl } from "react-intl";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Hint } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { AutoApplyHelp } from "@/components/skills/AutoApplyHelp";

import type { Skill } from "@/types/skill";

import { shownSkill } from "./defaultSkillText";
import { SkillCover } from "./SkillCover"
import { SkillKindBadge } from "./SkillKindIcon";

interface SkillCardProps {
  skill: Skill;
  onEdit: () => void;
  onDelete: () => void;
  onDuplicate: () => void;
  /** Turns the skill on or off. */
  onToggleEnabled: (enabled: boolean) => void;
  /** "Use automatically" on or off. */
  onToggleAuto: (autoApply: boolean) => void;
  /** False at the skills cap: a copy would not fit. */
  canDuplicate: boolean;
}

/**
 * One skill: its cover, its name, its `/command`, when to use it, its type and whether it applies on its own.
 * A click edits it; its switch turns it on or off. A default skill's Delete is shown
 * disabled, its hint saying to turn it off instead.
 */
export function SkillCard({ skill, onEdit, onDelete, onDuplicate, onToggleEnabled, onToggleAuto, canDuplicate }: SkillCardProps) {
  const intl = useIntl();
  const shown = shownSkill(intl, skill);
  const editLabel = intl.formatMessage({ id: "skills.edit_named", defaultMessage: "Edit skill {name}" }, { name: shown.name });

  return (
    <article
      data-testid="skill-card"
      data-enabled={skill.enabled}
      className="group relative flex min-w-0 flex-col gap-2.5 overflow-hidden rounded-2xl border border-line2 bg-card p-5 pt-0 shadow-card transition-colors hover:border-line focus-within:border-line"
    >
      {/* The whole card is the edit button; the action buttons and the switch sit above it. */}
      <button
        type="button"
        onClick={onEdit}
        aria-label={editLabel}
        className="absolute inset-0 rounded-2xl outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
      />
      <SkillCover
        skill={skill}
        sizes="(min-width: 768px) 400px, 92vw"
        className={cn("pointer-events-none -mx-5 mb-2 aspect-[16/9]", !skill.enabled && "opacity-60 grayscale")}
      />
      <div className="flex min-w-0 items-start justify-between gap-3">
        <div className={cn("min-w-0", !skill.enabled && "opacity-60")}>
          <h3 className="truncate font-medium text-ink">{shown.name}</h3>
          <p className="truncate font-mono text-xs text-faint">/{skill.slug}</p>
        </div>
        <div className="relative -mr-2 -mt-1.5 flex shrink-0 items-center opacity-100 transition-opacity md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100 [@media(hover:none)]:opacity-100">
          <Button variant="ghost" size="icon-xs" onClick={onEdit} aria-label={editLabel} tabIndex={-1} className="text-muted-foreground hover:text-ink">
            <Pencil className="size-3.5" />
          </Button>
          <Button
            variant="ghost"
            size="icon-xs"
            onClick={onDuplicate}
            disabled={!canDuplicate}
            aria-label={intl.formatMessage({ id: "skills.duplicate_named", defaultMessage: "Duplicate skill {name}" }, { name: shown.name })}
            className="text-muted-foreground hover:text-ink"
            data-testid="skill-duplicate"
          >
            <Copy className="size-3.5" />
          </Button>
          <Hint content={skill.isDefault ? intl.formatMessage({ id: "skills.default_no_delete", defaultMessage: "A default skill can’t be deleted. You can disable it instead." }) : null}>
            <Button
              variant="ghost"
              size="icon-xs"
              onClick={onDelete}
              disabled={skill.isDefault}
              aria-label={intl.formatMessage({ id: "skills.delete_named", defaultMessage: "Delete skill {name}" }, { name: shown.name })}
              className="text-muted-foreground hover:text-block-text"
              data-testid="skill-delete"
            >
              <Trash2 className="size-3.5" />
            </Button>
          </Hint>
        </div>
      </div>
      {skill.description && (
        <p className={cn("line-clamp-3 text-sm leading-relaxed text-muted-foreground", !skill.enabled && "opacity-60")}>
          {shown.description}
        </p>
      )}
      <div className="mt-auto flex items-center justify-between gap-3 pt-1">
        <div className={cn("flex min-w-0 flex-wrap items-center gap-1.5", !skill.enabled && "opacity-60")}>
          <SkillKindBadge kind={skill.kind} intl={intl} />
          {skill.isDefault && (
            <Badge variant="default" data-testid="skill-default">
              {intl.formatMessage({ id: "skills.card.default", defaultMessage: "Default" })}
            </Badge>
          )}
          {!skill.enabled && (
            <Badge variant="default" data-testid="skill-off">
              {intl.formatMessage({ id: "skills.card.off", defaultMessage: "Off" })}
            </Badge>
          )}
        </div>
        <Switch
          checked={skill.enabled}
          onCheckedChange={onToggleEnabled}
          aria-label={intl.formatMessage({ id: "skills.card.enabled_named", defaultMessage: "Use skill {name}" }, { name: shown.name })}
          className="relative shrink-0"
          data-testid="skill-enabled-toggle"
        />
      </div>
      {skill.enabled && (
        <div className="flex items-center justify-between gap-3 border-t border-line2 pt-2.5" data-testid="skill-auto-row">
          <span className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
            {intl.formatMessage({ id: "skills.card.auto", defaultMessage: "Use automatically" })}
            <AutoApplyHelp />
          </span>
          <Switch
            checked={skill.autoApply}
            onCheckedChange={onToggleAuto}
            aria-label={intl.formatMessage({ id: "skills.card.auto_named", defaultMessage: "Use {name} automatically" }, { name: shown.name })}
            className="relative shrink-0"
            data-testid="skill-auto-toggle"
          />
        </div>
      )}
    </article>
  );
}
