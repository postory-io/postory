"""The rules of an image prompt's two fields, shared by every writer of one.

The chat's image planner (``graph/pipeline/image_planner.PlannedImage``) and the post
editor's prompt writer (``services/images/prompt_writer``) describe ``prompt`` and
``prompt_verbatim`` to their model in these words, so both write a prompt alike. A light
module: the worker that runs the writer never loads the agent graph for them.
"""

PROMPT_FIELD = (
    "One or two sentences in the language the 'Image prompt language' line names. "
    "With photos / post_media: the change to "
    "make to them or what to take from them (the image model sees them; you have not). "
    "Without: the whole picture — subject, scene, words on it; with examples only, that "
    "whole new picture made in the examples' format. Never names a photo, post or other image."
)

PROMPT_VERBATIM_FIELD = (
    "ONLY when the User message asks to send the user's own "
    "prompt as is (\"use exactly this prompt\", \"don't change my prompt\"): that prompt "
    "copied character for character from the User message, line breaks too. Empty otherwise."
)
