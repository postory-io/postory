"use client";

import { useEffect, useRef, useState } from "react";
import { Loader2, Plus, RotateCw, SquareSlash } from "lucide-react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { SettingsSection } from "@/components/settings/SettingsSection";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { useAccessState } from "@/hooks/useAccessState";
import { useSkills } from "@/hooks/useSkills";
import { ApiError, isLimitError } from "@/services/api";
import { SKILL_NAME_MAX, type CreateSkillRequest, type Skill } from "@/types/skill";

import { SkillCard } from "./SkillCard";
import { SkillForm } from "./SkillForm";

/**
 * Settings → Skills: saved instructions the user calls
 * with `/command` in the chat, or Postory applies on its own when a request fits
 * their "when to use".
 */
export function SkillsSettings() {
  const intl = useIntl();
  const { skills, limit, isLoading, loaded, failed, refresh, create, update, remove } = useSkills();
  const { planFirst } = useAccessState();
  // The form: open on a skill (edit) or on null (create); closed when undefined.
  const [editing, setEditing] = useState<Skill | null | undefined>(undefined);
  const [deleting, setDeleting] = useState<Skill | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);

  const atLimit = skills.length >= limit;

  // ?edit=<id> (the pencil in the chat's skills popup) opens that skill's editor once the list is read (a failed read keeps it for the retry).
  const editParamDone = useRef(false);
  useEffect(() => {
    if (editParamDone.current || !loaded) return;
    editParamDone.current = true;
    const id = new URLSearchParams(window.location.search).get("edit");
    const skill = id ? skills.find((s) => s.id === id) : undefined;
    if (skill) setEditing(skill);
    // Dropped from the address, so a reload after closing the editor does not open it again.
    if (id) window.history.replaceState(window.history.state, "", window.location.pathname);
  }, [loaded, skills]);

  // A refusal is thrown back to the form, which says it.
  const save = async (draft: CreateSkillRequest) => {
    if (editing) {
      await update(editing.id, draft);
      toast.success(intl.formatMessage({ id: "skills.toast.updated", defaultMessage: "Skill saved" }));
    } else {
      await create(draft);
      toast.success(intl.formatMessage({ id: "skills.toast.created", defaultMessage: "Skill created" }));
    }
    setEditing(undefined);
  };

  /** The same skill under "<name> Copy": a new command from the server, on, never a default. */
  const duplicate = async (skill: Skill) => {
    const copyName = (name: string) =>
      intl.formatMessage({ id: "skills.copy_name", defaultMessage: "{name} Copy" }, { name });
    const room = SKILL_NAME_MAX - copyName("").length;
    try {
      await create({
        name: copyName(skill.name.slice(0, room).trimEnd()),
        description: skill.description,
        instructions: skill.instructions,
        kind: skill.kind,
        autoApply: skill.autoApply,
        always: skill.always,
        ...(skill.coverAssetId ? { coverAssetId: skill.coverAssetId } : {}),
      });
      toast.success(intl.formatMessage({ id: "skills.toast.duplicated", defaultMessage: "Skill duplicated" }));
    } catch (err) {
      if (isLimitError(err)) return; // Its own dialog is open already (services/api.ts).
      toast.error(err instanceof ApiError && err.code === "skill_limit_reached"
        ? intl.formatMessage({ id: "skills.form.limit", defaultMessage: "You have the most skills you can keep. Delete one to add another." })
        : intl.formatMessage({ id: "skills.toast.duplicate_failed", defaultMessage: "Couldn’t duplicate the skill. Try again." }));
    }
  };

  /** On or off: off, the skill applies nowhere and leaves the chat's / menu. */
  const toggleEnabled = async (skill: Skill, enabled: boolean) => {
    try {
      await update(skill.id, { enabled });
    } catch (err) {
      if (!isLimitError(err)) toast.error(intl.formatMessage({ id: "skills.toast.update_failed", defaultMessage: "Couldn’t save the skill. Try again." }));
    }
  };

  /** Use automatically: off, the skill stays in the / menu but runs only when called. */
  const toggleAuto = async (skill: Skill, autoApply: boolean) => {
    try {
      await update(skill.id, { autoApply });
    } catch (err) {
      if (!isLimitError(err)) toast.error(intl.formatMessage({ id: "skills.toast.update_failed", defaultMessage: "Couldn’t save the skill. Try again." }));
    }
  };

  const confirmDelete = async () => {
    if (!deleting) return;
    setIsDeleting(true);
    try {
      await remove(deleting.id);
      // Deleted from its editor: the editor closes with it.
      if (editing?.id === deleting.id) setEditing(undefined);
      setDeleting(null);
      toast.success(intl.formatMessage({ id: "skills.toast.deleted", defaultMessage: "Skill deleted" }));
    } catch {
      toast.error(intl.formatMessage({ id: "skills.toast.delete_failed", defaultMessage: "Couldn’t delete the skill. Try again." }));
    } finally {
      setIsDeleting(false);
    }
  };

  const createButton = (size: "sm" | "lg") => (
    <Button variant="accent" size={size} onClick={() => { if (!planFirst()) setEditing(null); }} disabled={atLimit} data-testid="skill-create">
      <Plus className="size-4" />
      {intl.formatMessage({ id: "skills.create", defaultMessage: "Create skill" })}
    </Button>
  );

  return (
    <SettingsSection
      title={intl.formatMessage({ id: "settings.tabs.skills", defaultMessage: "Skills" })}
      description={
        <>
          <p>
            {intl.formatMessage({
              id: "skills.page.description",
              defaultMessage: "Saved instructions. Type / in the chat to use one, or let Postory pick it when a request fits.",
            })}
          </p>
          {atLimit && (
            <p className="mt-1 text-xs text-wait-text" data-testid="skills-limit">
              {intl.formatMessage(
                { id: "skills.limit_reached", defaultMessage: "{max} of {max} skills. Delete one to add another." },
                { max: limit },
              )}
            </p>
          )}
        </>
      }
      actions={!isLoading && skills.length > 0 ? createButton("sm") : undefined}
    >
      {isLoading ? (
        <div className="flex items-center justify-center py-12">
          <Loader2 className="size-6 animate-spin text-muted-foreground" />
        </div>
      ) : failed ? (
        <EmptyState
          icon={SquareSlash}
          title={intl.formatMessage({ id: "skills.gallery.failed", defaultMessage: "Couldn’t load your skills" })}
          action={
            <Button variant="outline" onClick={() => void refresh()}>
              <RotateCw className="size-4" aria-hidden />
              {intl.formatMessage({ id: "skills.gallery.retry", defaultMessage: "Retry" })}
            </Button>
          }
          data-testid="skills-failed"
        />
      ) : skills.length === 0 ? (
        <EmptyState
          icon={SquareSlash}
          title={intl.formatMessage({ id: "skills.empty_title", defaultMessage: "No skills yet" })}
          description={intl.formatMessage({
            id: "skills.empty_description",
            defaultMessage: "Save an instruction once, then call it with / in any chat.",
          })}
          action={createButton("lg")}
          data-testid="skills-empty"
        />
      ) : (
        <div className="@container">
          <div className="grid grid-cols-1 items-stretch gap-4 @xl:grid-cols-2 @4xl:grid-cols-3" data-testid="skills-grid">
            {skills.map((skill) => (
              <SkillCard
                key={skill.id}
                skill={skill}
                onEdit={() => setEditing(skill)}
                onDelete={() => setDeleting(skill)}
                onDuplicate={() => void duplicate(skill)}
                onToggleEnabled={(enabled) => void toggleEnabled(skill, enabled)}
                onToggleAuto={(autoApply) => void toggleAuto(skill, autoApply)}
                canDuplicate={!atLimit}
              />
            ))}
          </div>
        </div>
      )}

      <SkillForm
        open={editing !== undefined}
        onOpenChange={(open) => { if (!open) setEditing(undefined); }}
        skill={editing ?? null}
        onSubmit={save}
        onSetEnabled={editing ? (enabled) => update(editing.id, { enabled }).then(() => undefined) : undefined}
        onDelete={editing ? () => setDeleting(editing) : undefined}
      />

      <AlertDialog open={!!deleting} onOpenChange={(open) => { if (!open && !isDeleting) setDeleting(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage({ id: "skills.delete.title", defaultMessage: "Delete skill?" })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage(
                { id: "skills.delete.description", defaultMessage: "“{name}” and its /{slug} command will be deleted." },
                { name: deleting?.name ?? "", slug: deleting?.slug ?? "" },
              )}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isDeleting}>
              {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
            </AlertDialogCancel>
            <Button variant="destructive" onClick={() => void confirmDelete()} disabled={isDeleting} data-testid="skill-confirm-delete">
              {isDeleting && <Loader2 className="size-4 animate-spin" />}
              {intl.formatMessage({ id: "common.delete", defaultMessage: "Delete" })}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SettingsSection>
  );
}
