"""Default validation for a provider's declared limits. Providers may refine each check."""

from __future__ import annotations

from dataclasses import replace


class NetworkValidation:
    def length_issue(self, field, limit, where):
        from fastapi import HTTPException
        from app.services.post_delivery_validation import issue_from_http

        unit = "graphemes" if self.text.counting == "graphemes" else "characters"
        return issue_from_http(field, "text_too_long", HTTPException(
            status_code=400, detail=f"{self.network_name} text exceeds {limit} {unit} in {where}",
        ))

    def part_text_issues(self, part, index, limit):
        from fastapi import HTTPException
        from app.services.post_delivery_validation import _LINK_RE, _where, issue_from_http
        from app.services.post_length import post_length

        field, where = f"parts[{index}].text", _where(index, part)
        issues = []
        if post_length(self.platform, part) > limit:
            issues.append(self.length_issue(field, limit, where))
        cap = self.text.max_links
        if cap is not None and len(_LINK_RE.findall(part)) > cap:
            issues.append(issue_from_http(field, "too_many_links", HTTPException(
                status_code=400, detail=f"{self.network_name} allows at most {cap} links per post ({where})",
            )))
        return issues

    def text_issues(self, post, connection, parts):
        from fastapi import HTTPException
        from app.services.post_delivery_validation import _HASHTAG_RE, _LINK_RE, issue_from_http

        limit = self.text.publish_limit(connection)
        issues = [issue for index, part in enumerate(parts) for issue in self.part_text_issues(part, index, limit)]
        cap = self.text.max_hashtags
        if parts and cap is not None and len(_HASHTAG_RE.findall(parts[0])) > cap:
            issues.append(issue_from_http("parts[0].text", "too_many_hashtags", HTTPException(
                status_code=400, detail=f"{self.network_name} takes at most {cap} hashtags in a caption",
            )))
        if parts and not self.link_in_first_part and _LINK_RE.search(parts[0]):
            issues.append(issue_from_http("parts[0].text", "link_in_first_part", HTTPException(
                status_code=400, detail=f"Move links out of the main {self.network_name} post",
            )))
        return issues

    def media_item_limit(self, connection):
        """Attachment count for this account, or the network default before connect."""
        return self.media.max_items_per_part

    def media_for_limit(self, max_items=None):
        """Account-sized albums grow with the server. Separate format ceilings only shrink."""
        m = self.media
        # A GIF can be its own attachment kind. Include it in the MIME list
        # consumed by upload pickers, even if the still-image list omits it.
        if m.max_gifs and m.image_mimes is not None and "image/gif" not in m.image_mimes:
            m = replace(m, image_mimes=m.image_mimes | {"image/gif"})
        if max_items is None or max_items == m.max_items_per_part:
            return m
        images = max_items if m.max_images == m.max_items_per_part and m.max_images > 0 else min(m.max_images, max_items)
        return replace(m, max_items_per_part=max_items, max_images=images,
                       max_videos=min(m.max_videos, max_items), max_gifs=min(m.max_gifs, max_items),
                       max_audios=min(m.max_audios, max_items))

    def post_types_for_limit(self, max_items=None):
        types = self.post_types()
        network_limit = self.media.max_items_per_part
        if max_items is None or network_limit == max_items:
            return types
        if len(types) == 1 and types[0].id == "post" and types[0].max_items == network_limit and network_limit > 0:
            return (replace(types[0], max_items=max_items),)
        return tuple(replace(kind, max_items=min(kind.max_items, max_items)) for kind in types)

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.post_delivery_validation import Issue

        rules = self.media_for_limit(max_items)
        cap = rules.max_items_per_part
        # An audio file is judged by its own rule (``publish_media_networks.audio_issues``), never as an image.
        items = [item for item in items if item.media_type != "audio"]
        videos = sum(item.media_type == "video" for item in items)
        gifs = sum(item.mime_type == "image/gif" for item in items) if rules.max_gifs else 0
        images = len(items) - videos - gifs
        issues = []
        if (len(items) > cap or images > rules.max_images or videos > rules.max_videos or gifs > rules.max_gifs
                or (gifs and (videos or images)) or (videos and images and not rules.mix_images_and_video)):
            issues.append(Issue(field, "unsupported_media_set", f"This combination of media cannot be posted to {self.label}."))
        if rules.image_mimes is not None and any(
            item.media_type != "video" and item.mime_type not in rules.image_mimes for item in items
        ):
            issues.append(Issue(field, "unsupported_image_type", f"{self.label} does not accept this image format."))
        return issues

    def post_media_issues(self, post, connection, destination_media):
        from app.services.post_delivery_validation import Issue
        from app.services.publish_media_meta import post_type_of
        from app.services.publish_media_preflight import _part_label

        max_items = self.media_item_limit(connection)
        first = destination_media[0] if destination_media else []
        first_kind = first[0].media_type if first else None
        chosen = post_type_of(post, connection.id, self, item_count=len(first), media_kind=first_kind)
        post_type = next(kind for kind in self.post_types_for_limit(max_items) if kind.id == chosen)
        issues = []
        for index, items in enumerate(destination_media):
            if items:
                issues.extend(self.part_media_issues(items, _part_label(post, index), field=f"media.parts[{index}]",
                                                    max_items=max_items))
        if not first and post_type.media_required:
            issues.append(Issue("media", "media_required", f"{self.label} {post_type.label} requires media."))
        label = f"{self.label} {post_type.label}"
        if first and post_type.required_kind and not any(item.media_type == post_type.required_kind for item in first):
            issues.append(Issue("media", "required_media_kind",
                                f"Add a {post_type.required_kind} to this {self.label} post."))
        if first and len(first) < post_type.min_items:
            issues.append(Issue("media", "too_few_media", f"{label} takes at least {post_type.min_items} attachments."))
        # An instance may raise its default attachment count; only a narrower
        # post type adds its own count cap to the account's network rules.
        if len(first) > post_type.max_items and post_type.max_items < max_items:
            issues.append(Issue("media", "too_many_media", f"{label} takes at most {post_type.max_items} attachments."))
        media_kinds = {
            "gif" if self.media.max_gifs and item.mime_type == "image/gif" else item.media_type
            for item in first if item.media_type != "audio"  # audio's own rule judges it
        }
        if media_kinds.difference(post_type.media_kinds):
            issues.append(Issue("media", "post_type_media", f"This media type cannot be posted as a {label}."))
        return issues
