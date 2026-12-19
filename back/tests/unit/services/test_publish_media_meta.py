"""Instagram's and Facebook's media preflight: the problem list
names why before publish, from the providers' numbers, instead of X's rules."""

from __future__ import annotations

from types import SimpleNamespace

from app.services.posts.media_url_rules import _issues_for
from app.services.publish_media_meta import (
    collect_facebook_media_issues,
    collect_instagram_media_issues,
)
from app.services.publish_media_preflight import collect_media_issues
from tests.factories import make_connection, make_post, make_post_media, make_user

MB = 1024 * 1024


def _img(mime="image/jpeg", size=MB, width=None, height=None):
    return SimpleNamespace(media_type="image", mime_type=mime, file_size=size, width=width, height=height)


def _vid(seconds=20.0, size=10 * MB, width=1080, height=1920, fps=30.0, mime="video/mp4"):
    return SimpleNamespace(media_type="video", mime_type=mime, file_size=size, duration_seconds=seconds,
                           width=width, height=height, frame_rate=fps)


def _codes(issues):
    return [i.code for i in issues]


def test_an_instagram_carousel_is_not_held_to_bluesky_four_images():
    five = [_img() for _ in range(5)]
    assert _issues_for("instagram", five, "") == _issues_for("x", five, "") == []
    assert _codes(_issues_for("bluesky", five, "")) == ["unsupported_media_set"]
    assert _codes(collect_instagram_media_issues([_img()] * 21)) == ["too_many_media"]


def test_post_types_take_their_counts_and_kinds():
    assert _codes(collect_instagram_media_issues([_img(), _img()], post_type="post")) == ["too_many_media"]
    assert _codes(collect_instagram_media_issues([_img()], post_type="carousel")) == ["carousel_needs_more_media"]
    assert _codes(collect_instagram_media_issues([_img()], post_type="reel")) == ["reel_needs_one_video"]
    assert collect_instagram_media_issues([_vid()], post_type="reel") == []
    assert _codes(collect_instagram_media_issues([_img(), _vid()], post_type="story")) == ["too_many_media"]


def test_png_and_webp_pass_gif_does_not():
    assert collect_instagram_media_issues([_img("image/png"), _img("image/webp")], post_type="carousel") == []
    issues = collect_instagram_media_issues([_img("image/gif")], post_type="post")
    assert _codes(issues) == ["unsupported_image_type"]
    assert "JPEG, PNG and WebP" in issues[0].message


def test_feed_photo_shape_is_refused_with_the_reason_but_a_story_takes_9_16():
    tall = _img(width=1080, height=1920)
    issues = collect_instagram_media_issues([tall], post_type="post")
    assert _codes(issues) == ["image_aspect_ratio"] and "4:5" in issues[0].message
    assert collect_instagram_media_issues([tall], post_type="story") == []
    assert collect_instagram_media_issues([_img(width=1080, height=1350)], post_type="post") == []  # exactly 4:5
    assert collect_instagram_media_issues([_img(width=1910, height=1000)] * 2, post_type="carousel") == []
    assert collect_instagram_media_issues([_img()], post_type="post") == []  # size unknown: checked at delivery


def test_video_specs_reel_and_story():
    assert _codes(collect_instagram_media_issues([_vid(seconds=16 * 60)], post_type="reel")) == ["video_too_long"]
    assert _codes(collect_instagram_media_issues([_vid(seconds=61)], post_type="story")) == ["video_too_long"]
    assert _codes(collect_instagram_media_issues([_vid(size=150 * MB)], post_type="story")) == ["video_too_large"]
    assert collect_instagram_media_issues([_vid(size=150 * MB)], post_type="reel") == []
    assert _codes(collect_instagram_media_issues([_vid(seconds=2)], post_type="reel")) == ["video_too_short"]
    # Instagram fits a wide, slow or fast video itself: never refused here.
    for kind in ("reel", "story"):
        assert collect_instagram_media_issues([_vid(width=3840, height=2160)], post_type=kind) == []
        assert collect_instagram_media_issues([_vid(fps=120)], post_type=kind) == []
        assert collect_instagram_media_issues([_vid(fps=10)], post_type=kind) == []
    assert _codes(collect_instagram_media_issues([_vid(mime="video/webm")], post_type="reel")) == ["unsupported_video_type"]


def test_facebook_photos_or_one_video_from_its_provider():
    assert collect_facebook_media_issues([_img() for _ in range(10)]) == []
    assert _codes(collect_facebook_media_issues([_img() for _ in range(11)])) == ["too_many_media"]
    assert _codes(collect_facebook_media_issues([_vid(), _vid()])) == ["too_many_videos"]
    assert _codes(collect_facebook_media_issues([_img(), _vid()])) == ["mixed_media"]
    assert _codes(collect_facebook_media_issues([_img()], post_type="reel")) == ["reel_needs_one_video"]
    issues = collect_facebook_media_issues([_img("image/webp")])
    assert _codes(issues) == ["unsupported_image_type"] and "JPEG and PNG" in issues[0].message
    # Page photos may be 10 MB (Meta's /photos reference); the upload cap holds them to 8 MB.
    assert _codes(_issues_for("facebook", [_img(size=8 * MB)], "")) == []
    assert _codes(_issues_for("facebook", [_img(size=9 * MB)], "")) == ["image_too_large"]


def _ig_conn(db, user):
    # The comment scope: a part 2+ is a comment, refused without it (capability_state).
    return make_connection(db, user, platform="instagram", platform_auth_meta='{"auth_variant": "facebook_login"}',
                           granted_scopes="instagram_basic instagram_content_publish instagram_manage_comments")


def test_the_draft_problem_list_names_instagram_reasons(db):
    user = make_user(db, is_admin=True)
    conn = _ig_conn(db, user)
    empty = make_post(db, user, social_connection_id=conn.id)
    assert _codes(collect_media_issues(db, empty, [conn])) == ["media_required"]

    carousel = make_post(db, user, social_connection_id=conn.id,
                         per_connection_settings={str(conn.id): {"post_type": "carousel"}})
    make_post_media(db, carousel, mime_type="image/jpeg")
    assert _codes(collect_media_issues(db, carousel, [conn])) == ["carousel_needs_more_media"]

    story = make_post(db, user, social_connection_id=conn.id, first_comment="hi",
                      per_connection_settings={str(conn.id): {"post_type": "story"}})
    make_post_media(db, story, mime_type="image/jpeg")
    assert "story_no_comments" in _codes(collect_media_issues(db, story, [conn]))


def test_instagram_caption_takes_30_hashtags_and_2200_characters(db):
    from app.services.post_delivery_validation import collect_part_issues

    user = make_user(db, is_admin=True)
    conn = _ig_conn(db, user)
    post = make_post(db, user, social_connection_id=conn.id)
    tags = " ".join(f"#tag{i}" for i in range(30))
    assert collect_part_issues(post, conn, [f"Launch {tags}"]) == []
    issues = collect_part_issues(post, conn, [f"Launch {tags} #one_more"])
    assert _codes(issues) == ["too_many_hashtags"] and "30 hashtags" in issues[0].message
    assert issues[0].field == "parts[0].text"
    # A comment part is not a caption: its hashtags are not counted.
    assert collect_part_issues(post, conn, ["Launch", f"{tags} #one_more"]) == []
    long = collect_part_issues(post, conn, ["x" * 2201])
    assert _codes(long) == ["text_too_long"] and "2200" in long[0].message
    assert collect_part_issues(post, conn, ["x" * 2200]) == []


def test_an_unchosen_instagram_post_type_follows_its_media(db):
    """An AI app or API client sets no post type: 2+ images are a carousel (what
    list_accounts / get_platform_rules promise), one is a post; an explicit
    post or story still takes one."""
    user = make_user(db, is_admin=True)
    conn = _ig_conn(db, user)

    def _post(**settings):
        post = make_post(db, user, social_connection_id=conn.id,
                         per_connection_settings={str(conn.id): settings} if settings else None)
        return post

    unset_two = _post()
    for position in range(2):
        make_post_media(db, unset_two, mime_type="image/jpeg", position=position)
    assert collect_media_issues(db, unset_two, [conn]) == []

    unset_one = _post(collaborators=["a.b"])
    make_post_media(db, unset_one, mime_type="image/jpeg")
    assert collect_media_issues(db, unset_one, [conn]) == []

    for chosen in ("post", "story"):
        explicit = _post(post_type=chosen)
        for position in range(2):
            make_post_media(db, explicit, mime_type="image/jpeg", position=position)
        assert "too_many_media" in _codes(collect_media_issues(db, explicit, [conn])), chosen


def test_one_function_names_the_effective_post_type():
    from app.services.networks.facebook import PROVIDER as FACEBOOK
    from app.services.networks.instagram import PROVIDER as INSTAGRAM
    from app.services.publish_media_meta import post_type_of

    def post(**settings):
        return SimpleNamespace(per_connection_settings={"c": settings})

    assert post_type_of(post(), "c", item_count=2) == "carousel"
    assert post_type_of(post(), "c", item_count=1) == "post"
    assert post_type_of(post(post_type="bogus"), "c", item_count=3) == "carousel"
    assert post_type_of(post(post_type="post"), "c", item_count=2) == "post"
    assert post_type_of(post(post_type="story"), "c", item_count=2) == "story"
    assert INSTAGRAM.effective_post_type(None, 0) == "post"
    # Facebook's several photos are one post (an album): nothing follows the count.
    assert post_type_of(post(), "c", FACEBOOK, item_count=5) == "post"
    assert FACEBOOK.effective_post_type("reel", 1) == "reel"


def test_later_facebook_parts_are_comments_one_photo_and_no_video():
    """Parts 2+ go out as comments (one photo at most, no video,
    ``facebook_publish``); preflight refuses them before part 1 goes live."""
    from app.services.publish_media_meta import collect_facebook_post_issues

    post, conn = SimpleNamespace(per_connection_settings=None), SimpleNamespace(id="c")
    assert collect_facebook_post_issues(post, conn, [[_img()], [_img()], []]) == []
    assert collect_facebook_post_issues(post, conn, [[], [_img()]]) == []
    issues = collect_facebook_post_issues(post, conn, [[_img()], [_img(), _img()], [_vid()]])
    assert [(i.field, i.code) for i in issues] == [
        ("media.parts[1]", "comment_media"), ("media.parts[2]", "comment_media"),
    ]
    assert issues[0].message == "A Facebook comment takes one photo at most, and no video"
    # Part 1 without media is still judged on its comments.
    assert _codes(collect_facebook_post_issues(post, conn, [[], [_vid()]])) == ["comment_media"]
    # A post answering a received comment is a comment itself.
    answer = SimpleNamespace(per_connection_settings=None, reply_to_platform_post_id="901_1")
    assert _codes(collect_facebook_post_issues(answer, conn, [[_img(), _img()]])) == ["comment_media"]
    assert collect_facebook_post_issues(answer, conn, [[_img()]]) == []


def test_the_facebook_comment_rule_reads_its_provider_fact(monkeypatch):
    """The limit is the provider's ``comment_media`` (served by
    ``GET /api/networks``, read by the composer), never a number of its own."""
    from app.services.networks.base import CommentMediaRules
    from app.services.networks.facebook import PROVIDER as FACEBOOK
    from app.services.networks.registry import describe
    from app.services.publish_media_meta import collect_facebook_post_issues

    assert describe("facebook")["comment_media"] == {"max_images": 1, "max_videos": 0}
    assert describe("x")["comment_media"] is None
    post, conn = SimpleNamespace(per_connection_settings=None), SimpleNamespace(id="c")
    monkeypatch.setattr(FACEBOOK, "comment_media", CommentMediaRules(max_images=2, max_videos=1))
    assert collect_facebook_post_issues(post, conn, [[_img()], [_img(), _img()], [_vid()]]) == []
    assert _codes(collect_facebook_post_issues(post, conn, [[_img()], [_img(), _img(), _img()]])) == ["comment_media"]


def test_a_meta_post_with_media_takes_no_words_other_parts_and_networks_do(db):
    """An Instagram photo, a story, a Facebook photo or video post goes
    out with no text; a text-only post, a later part, an answer and every other
    network keep "Every multipart part must contain text"."""
    from app.services.post_delivery_validation import collect_part_issues, validate_effective_parts
    from tests.factories import (
        make_bluesky_connection, make_linkedin_connection, make_threads_connection, make_x_connection,
    )

    user = make_user(db, is_admin=True)
    ig = _ig_conn(db, user)
    fb = make_connection(db, user, platform="facebook")

    def post(conn, media=None, **extra):
        row = make_post(db, user, content="", social_connection_id=conn.id, **extra)
        if media:
            make_post_media(db, row, media_type=media)
        db.refresh(row)
        return row

    photo = post(ig, "image")
    assert collect_part_issues(photo, ig, [""]) == []
    validate_effective_parts(photo, ig, [""])  # the publish/schedule gate
    story = post(ig, "image", per_connection_settings={str(ig.id): {"post_type": "story"}})
    assert collect_part_issues(story, ig, ["  "]) == []
    assert collect_part_issues(post(fb, "image"), fb, [""]) == []
    assert collect_part_issues(post(fb, "video"), fb, [""]) == []

    assert _codes(collect_part_issues(post(fb), fb, [""])) == ["empty_part"]
    assert _codes(collect_part_issues(post(ig), ig, [""])) == ["empty_part"]
    later = collect_part_issues(photo, ig, ["", ""])
    assert [(i.field, i.code) for i in later] == [("parts[1].text", "empty_part")]
    answer = post(ig, "image", reply_to_platform_post_id="c1")
    assert _codes(collect_part_issues(answer, ig, [""])) == ["empty_part"]
    # X takes an image-only post too (POST /2/tweets with media alone).
    x = make_x_connection(db, user)
    assert collect_part_issues(post(x, "image"), x, [""]) == []
    assert _codes(collect_part_issues(post(x), x, [""])) == ["empty_part"]
    for other in (make_threads_connection(db, user),
                  make_bluesky_connection(db, user), make_linkedin_connection(db, user)):
        assert _codes(collect_part_issues(post(other, "image"), other, [""])) == ["empty_part"], other.platform
