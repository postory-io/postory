"""Which media a draft part may take from a URL — the rule half of
``media_from_url`` (split off at the 500-line cap, when the rule
started following the draft's platform).

The collectors are ``publish_media_preflight``'s, the ones ``preflight_publish``
and the publishers enforce, so an attachment accepted here is one a publish
accepts. A draft with no account is held to X's rules, as it always was — but an
audio file, which X never takes, is judged only once accounts are chosen. The
video byte caps are ``media_video_caps``' (``_video_limit``: each network's
provider, through ``registry.attachment_limits``).

A draft with several accounts holds its media once, on the Post, so
a file must suit EVERY account: :func:`rule_targets` snapshots the platform, label and
attachment limit for each destination, each account is judged by its
own provider and attachment limit, and a refusal names each account that cannot take
the file (``accounts_refusing``). A one-account draft takes none of that path.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session, load_only

from app.mcp.errors import McpFailure
from app.models.post import Post


class _Candidate:
    """A stand-in ``PostMedia`` for a rule check before the row exists.

    The collectors read ``.media_type``, ``.mime_type`` and (Threads, Bluesky)
    ``.file_size``; a size not known yet is 0 and the cap re-runs on the bytes.
    """

    def __init__(
        self, media_type: str = "image", mime_type: str = "image/jpeg", file_size: int = 0
    ) -> None:
        self.file_size = file_size
        self.media_type = media_type
        self.mime_type = mime_type


def _possible_attachments(platform):
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform) or PROVIDERS["x"]
    formats = provider.media.image_mimes or {"image/jpeg"}
    images = [_Candidate("image", mime) for mime in sorted(formats - {"image/gif"})]
    return [*images, _Candidate("image", "image/gif"), _Candidate("video", "video/mp4")]


def _issues_for(platform: str, items: list, suffix: str, field: str = "media", max_items: int | None = None,
                accountless: bool = False) -> list:
    """The draft platform's media collector (``publish_media_preflight``). A draft
    with no account (``accountless``) leaves its audio to be judged when accounts are
    chosen (``MediaTarget.accountless``)."""
    from app.services.networks.registry import PROVIDERS
    from app.services.publish_media_networks import file_limit_issues

    if accountless:
        items = [item for item in items if getattr(item, "media_type", None) != "audio"]
    provider = PROVIDERS.get(platform) or PROVIDERS["x"]
    return file_limit_issues(provider.platform, items, field) or provider.part_media_issues(
        items, suffix, field=field, max_items=max_items
    )


def _platform_of(db: Session, post: Post) -> str:
    """The draft's target platform; ``x`` for a draft with no account."""
    from app.models.social_connection import SocialConnection

    if post.social_connection_id is None:
        return "x"
    platform = (
        db.query(SocialConnection.platform)
        .filter(SocialConnection.id == post.social_connection_id)
        .scalar()
    )
    return platform or "x"


@dataclass(frozen=True)
class MediaTarget:
    platform: str
    label: str
    max_items: int | None = None
    #: A draft with no account, held to X's rules (``rule_targets``): its audio waits for its accounts.
    accountless: bool = False


def rule_targets(db: Session, post: Post) -> list[MediaTarget]:
    """Snapshot only attachment facts before the downloader releases its database transaction."""
    from app.mcp import draft_accounts
    from app.mcp.default_account import label
    from app.models.social_connection import SocialConnection
    from app.services.networks.registry import PROVIDERS, acting_user, network_available

    multiple = draft_accounts.is_multi(post)
    # A paused account still supplies media rules for its saved draft, alone or
    # beside others (its lower cap holds the shared media too); a hidden preview
    # account (network_available false) stays out.
    accounts = draft_accounts.current_targets(db, post, paused=True) if multiple else []
    if not accounts and post.social_connection_id is not None:
        primary = db.query(SocialConnection).options(load_only(
            SocialConnection.platform, SocialConnection.platform_username, SocialConnection.platform_display_name,
            SocialConnection.platform_auth_meta,
        )).filter_by(id=post.social_connection_id, user_id=post.user_id).first()
        # Do not reintroduce a hidden preview account filtered out of current_targets.
        if primary is not None and (not multiple or network_available(acting_user(), primary.platform)):
            accounts = [primary]
    targets = []
    for account in accounts:
        provider = PROVIDERS.get(account.platform)
        targets.append(MediaTarget(account.platform, label(account),
                                   provider.media_item_limit(account) if provider else None))
    return targets or [MediaTarget("x", "X", accountless=True)]


def _targets(platform):
    return [MediaTarget(platform, platform)] if isinstance(platform, str) else platform


def platforms_in(platform) -> list[str]:
    return list(dict.fromkeys(target.platform for target in _targets(platform)))


#: What a draft with several accounts can do about a file one account refuses.
MULTI_HINT = (
    "The file is stored once for every account of the draft. Drop the account "
    "that cannot take it (update_draft connection_ids), spread the files over "
    "several parts, or make a separate draft for that account."
)
#: The same, when the file itself breaks an account's limit (no part takes it).
MULTI_FILE_HINT = (
    "This file was not attached, and the same file is refused again. Make a new "
    "file within the limit named above (get_platform_rules lists each network's "
    "limits) and attach that, drop the account that cannot take it "
    "(update_draft connection_ids), or make a separate draft for that account."
)
#: A one-account draft's file that itself breaks the network's limit
#: (``publish_media_networks.FILE_ISSUE_CODES``): room in the part would not help.
FILE_HINT = (
    "This file was not attached, and the same file is refused again. Make a new "
    "file within the limit named above (get_platform_rules lists the network's "
    "limits) and attach that."
)


def _check_x_rule(items: list, suffix: str, part: int, platform="x", *, post_id=None) -> None:
    """The platform's media rule (``publish_media_preflight``) as an MCP refusal.

    The same collector the draft validation and the publisher enforce, so an
    attachment this accepts is one ``preflight_publish`` accepts. ``issues``
    names which rule (on X ``too_many_videos``, ``mixed_media``,
    ``gif_not_combinable``, ``too_many_images``). ``platform`` may be the
    accounts of a draft with several (:func:`rule_targets`): each is judged.
    ``post_id`` rides on the refusal, so /api/v1's hint names its routes.
    """
    targets = _targets(platform)
    if not targets:
        return
    field = f"media.parts[{part - 1}]"
    problems = []
    for target in targets:
        issues = _issues_for(target.platform, items, suffix, field, target.max_items, target.accountless)
        if issues:
            problems.append((target, issues))
    _raise_media_issues(problems, multiple=len(targets) > 1, post_id=post_id)


def multi_hint(file_only: bool) -> dict:
    """The hint of a several-account refusal: a file that itself breaks an
    account's limit needs a new file, never another part."""
    if file_only:
        return {"hint": MULTI_FILE_HINT, "hint_id": "media_multi_account_file"}
    return {"hint": MULTI_HINT, "hint_id": "media_multi_account"}


def _raise_media_issues(problems, *, multiple, part_full=False, post_id=None):
    """Refuse with the first account's issues. The hint follows their codes: a
    file that itself breaks a limit (every issue a FILE code) is answered "make
    a new file", a full part (any count or mix issue, or ``part_full``: no file
    tried yet) "free the part"."""
    if not problems:
        return
    from app.services.publish_media_networks import file_issues_only

    file_only = not part_full and all(file_issues_only(issues) for _target, issues in problems)
    # The draft the hint's routes act on (``v1_rest_text`` fills {post_id}).
    draft = str(post_id) if post_id is not None else None
    if multiple:
        refusing = [
            {"label": target.label, "platform": target.platform, "code": issues[0].code, "message": issues[0].message}
            for target, issues in problems
        ]
        messages = dict.fromkeys(account["message"].rstrip(".") for account in refusing)
        raise McpFailure(
            "Not every account of this draft can take this file. " + ". ".join(messages) + ".",
            code="validation_failed",
            issues=[issue.to_dict() for issue in problems[0][1]],
            accounts_refusing=refusing,
            post_id=draft,
            **multi_hint(file_only),
        )
    target, issues = problems[0]
    if file_only:
        raise McpFailure(
            issues[0].message,
            code="validation_failed",
            issues=[issue.to_dict() for issue in issues],
            platform=target.platform,
            post_id=draft,
            hint=FILE_HINT,
            hint_id="media_file_unfit",
        )
    from app.services.post_delivery_validation import _threads_parts

    # "another part" only where the network takes several (its registry entry).
    several = _threads_parts(target.platform)
    raise McpFailure(
        issues[0].message,
        code="validation_failed",
        issues=[issue.to_dict() for issue in issues],
        platform=target.platform,
        post_id=draft,
        hint="remove_media frees the part, or attach to another part." if several
        else "remove_media frees the post's media: this network takes one part.",
        hint_id="media_free_part" if several else "media_free_only_part",
    )


def _refuse_if_part_full(part_media: list, suffix: str, part: int, platform="x", *, post_id=None) -> None:
    """Refuse before any download when the platform would accept nothing more
    (for a draft with several accounts: when any of them would not)."""
    targets = _targets(platform)
    problems = []
    field = f"media.parts[{part - 1}]"
    # A part holding audio refuses every stand-in, each for its own reason; the
    # file's real kind (``admit``, after the sniff) names the right one: a second
    # audio ``too_many_audio``, anything else ``audio_not_alone``.
    if any(getattr(item, "media_type", None) == "audio" for item in part_media):
        return
    for target in targets:
        first = None
        for candidate in _possible_attachments(target.platform):
            issues = _issues_for(target.platform, [*part_media, candidate], suffix, field, target.max_items,
                                 target.accountless)
            if not issues:
                break
            first = first or issues
        else:
            problems.append((target, first))
    _raise_media_issues(problems, multiple=len(targets) > 1, part_full=True, post_id=post_id)
