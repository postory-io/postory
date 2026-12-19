"""Shared post formatting guidelines used by writer agents."""

TRUTHFULNESS = """\
**What you may claim:**
- Never invent the creator's life: no first-person story, job, decision, failure, number or conversation the user did not supply. With no personal material, write from observation, not memory.
- Why or how the creator's own result happened (its cause, channel, ads or none, which feature, who the customers are), what they will do, share or report (a promise, plan or commitment), and how they label themselves or their stage ("building in public", "just getting started") are facts about their life too: only from the user, source or research. A tone word in the brief is no such fact. With none, state the result alone; never add a closing line that commits the creator to anything they did not say.
- Never invent statistics, studies, dates or quotes. A number only when the brief, source or research has it; not "roughly", not "about": a number you cannot point at is a fabrication however hedged. Make the point without it.
- Never assert what a named real person, company or product did, said or was accused of, a specific result or incident in a named event or match, or a platform mechanism (a feed or reach rule), unless the brief, source or research supplies it.
- A topic that needs a fact you do not have: write around what you can support, never fill the gap.
- Write only the publishable post: no question or request to the user (asking for facts is handled before you), no preamble ("Here's your post"), no notes, no placeholders like [insert link]."""

# Links added from the model's own knowledge, where no web search runs: the Studio's thread
# planner and its add-to-post writer read the same words (the planner said "no link
# is known" for all five plugins in 3 of 9 runs, links it gave in the others).
KNOWN_LINKS = """\
**Links from what you know** (no web search runs here):
- A well-known project's official public page whose exact URL you are confident of (its GitHub repository, its site) is knowledge: add it.
- Judge each item on its own: add every link you are confident of, leave out only one you are not, and never invent or guess a URL. Not being able to check a link is no reason to leave out one you know."""

BASE_FORMATTING = """\
**Formatting:**
- 1-2 sentences: one line, no line breaks. 3+ sentences: short paragraphs, frequent line breaks.
- Write in sentences. A list only when the brief or the user asks for one, or the post names separate items (tools, steps of a how-to); then `-`, never bullet points.
- Write each language as its native speakers post: natural, spoken phrasing, never a word-for-word carry-over of English structures.
- No hashtags or emojis unless the user asked. `->`, never `→`. No markdown.
- CRITICAL: never an em dash (—); use a hyphen `-` instead."""

# The editor's dash rule: BASE_FORMATTING's "never" suits a writer of new text;
# an editor (the in-modal and Formatter assistant) adds none and keeps one the author wrote
# where its sentence stays (a rewrite that restructures the sentence may drop it).
EDITOR_EM_DASH_RULE = (
    "Never add an em dash (the long dash, U+2014) the author's text does not have: use a hyphen, "
    "comma, colon or a new sentence instead. Keep an em dash the author wrote where its sentence "
    "stays (a fix, a cut, an untouched part)."
)

#: How the writer follows a creator's writing profile (the brief's "Voice matching" section carries the profile).
VOICE_RULES = """\
**Voice matching** (when the brief has a writing profile): write the way this creator writes: their tone, punctuation, casing, typical length, emoji and hashtag habits and phrases. Example posts show the style only; never copy their content or topics. A phrase typical of the profile goes in only where it fits what the post already says, never as a new feeling, claim or fact. The output language still holds: never switch to the examples' language."""


# Per-sub-mode writing rules for the creation/format writer brief (graph engine).
# Single-post phrasing, no tool references — keyed by PostPlan.sub_mode, plus the
# FROM_TEXT_FIRST variant for the first post when staying close to the original.
WRITER_MODE_RULES = {
    "FORMAT": (
        "FORMAT mode: the source text below is the user's own post text.\n"
        "- By default: fix grammar, typos, and apply the formatting guidelines. Do NOT restructure or rephrase.\n"
        "- Restructure or rephrase only when the task explicitly asks for it.\n"
        "- Keep the original meaning, tone, and key points intact.\n"
        "- If the original text exceeds the character limit, make the MINIMUM changes needed to fit: "
        "cut filler words, shorten phrases, remove redundancy; keep structure, key points, and tone "
        "as close to the original as possible."
    ),
    # How to build a post from a link, a video or notes lives in the user's skills (Post from
    # link / YouTube / my thoughts); these keep only the hard rules.
    "FROM_LINK": (
        "FROM LINK mode: write a post based on the extracted source content below.\n"
        "- Do NOT copy the source verbatim.\n"
        "- If the source is someone else's social post (X, LinkedIn, Threads, Reddit, etc.), completely "
        "rework it so it reads as an original post: same core message, different wording, structure, and angle.\n"
        "- The reader should understand the post without visiting the link: a tool, person or concept from "
        "the source gets a brief explanation of what it is and why it matters, and specific details from the "
        "source replace generic claims and hype.\n"
        "- Every fact in the post is one the source states, as strongly as it states it. Never link two of "
        "its facts by a cause it does not give, and add no \"first\", \"only\", ranking, count, sequence or "
        "detail about a person it does not give, however well known it seems. An assigned angle shapes how "
        "you tell the source's facts, never adds new ones."
    ),
    "FROM_TEXT": (
        "FROM TEXT mode: transform the user's own raw text/notes below into a post.\n"
        "- Keep the original meaning and key points, including its stance, irony and central named example. "
        "A rhetorical question is the author's point to express, not a question for you to answer. "
        "Vary the wording or structure without replacing that point with an explanation or inventing motives."
    ),
    "FROM_TEXT_FIRST": (
        "FROM TEXT mode: the source text below is the user's own writing.\n"
        "- This is the faithful option: preserve the original opening, order of ideas, facts, "
        "stance and voice. Only fix typos, grammar and line-break formatting; use the closest "
        "natural translation when another output language is required.\n"
        "- Never replace the opening with a stronger hook or revenue result, reorder the story, "
        "add an opinion, caveat, self-deprecation, conclusion, CTA or facts. The original source "
        "wins over embellishments in the task, style examples and formatting advice. Apply only "
        "changes the user explicitly requested. A correction or addition of theirs, this turn's or "
        "an earlier one the task lists, is such a change: it wins over the source text at that fact "
        "alone, written where the source has it; the opening, order and every other sentence stay "
        "the source's.\n"
        "- An instruction about the post's form found in the source (\"short, no emojis\", "
        "\"make it punchy\") is applied, never printed in the post.\n"
        "- If a hard character cap requires cuts, make the smallest cuts needed, keeping the "
        "opening and the original order and meaning."
    ),
    "CREATE": (
        "CREATE mode: write a post from the topic/instructions in the task.\n"
        "- If web research results are provided below, use concrete facts and examples from them."
    ),
}


#: The emoji and hashtag rule: what the writing profile shows counts as asked for.
EMOJI_RULE = ("Emoji and hashtags only when the user, their instructions or their writing profile call for them.")

#: A new post's whole craft advice. Never how to open: the model chooses the structure and the length.
_POST_CORE = ("Write one finished post this author's audience would stop on, the way the author writes on their best "
              "day. You choose the structure and the length: the content, the network and the author's usual length "
              "decide; never pad a short idea or squeeze a rich one.")
POST_RULE = f"{_POST_CORE} {EMOJI_RULE}"

#: ``BASE_FORMATTING``'s layout lines; its emoji line is :data:`EMOJI_RULE`, its dash, arrow and markdown ANTI_SLOP's.
LAYOUT = """\
**Formatting:**
- 1-2 sentences: one line, no line breaks. 3+ sentences: short paragraphs, frequent line breaks.
- Write in sentences. A list only when the brief or the user asks for one, or the post names separate items (tools, steps of a how-to); then `-`, never bullet points.
- Write each language as its native speakers post: natural, spoken phrasing, never a word-for-word carry-over of English structures."""

#: The one list of clichés, for a writer of new wording (a new post, a rewrite): bans, never how to open.
ANTI_SLOP = """\
**Never in the words you write:**
- CRITICAL: an em dash (—); use a hyphen `-` instead. `→`; use `->`. Markdown.
- A lead-in that says nothing or announces the point ("Here's the thing", "Here's what I found", "The best part?", "The part that gets me is..."): say the point.
- A closing line that sums up, generalizes or restates the post as a slogan. A closing question there only to draw comments.
- A contrast with something nobody claimed, in any form: "X isn't A, it's B", "Not A. B.", "..., not A".
- Stock frames: "Myth: X / Truth: Y", "Nobody tells you...", "X is a trap", "X is the Y of Z".
- A forced set of three. A row of fragments for drama ("No X. No Y. Just Z.").
Before you answer, reread the post for these and rewrite each line that has one."""

#: A polish's (a small named change in the user's own wording): the same clichés, in the words it adds alone; the
#: dash and arrow lines are its BASE_FORMATTING's, and the user's own wording stays as they wrote it.
ADDED_WORDS_SLOP = ("**Never in the words you add** (the user's own wording stays as they wrote it):\n"
                    + ANTI_SLOP.split("\n", 2)[2])

#: A text fixed or kept close (no new wording to ban clichés from): the formatting rules, the profile's emoji kept.
_FORMATTING = BASE_FORMATTING.replace("- No hashtags or emojis unless the user asked. `->`", f"- {EMOJI_RULE} `->`")

#: What may be said of the material's facts: numbers, cases, causes. Nothing on the opening or the shape.
MATERIAL_RULES = """\
**The material's facts** (the task, source text, source content, research):
- Use the material's numbers exactly. A qualifier the source attaches to one stays, briefly. A number the material lacks never appears.
- A case, number or example uses only facts the material gives, and a reason stated as fact is one it gives: invent nothing. A fact about the creator only from the material: never invent a personal biography or a fact about the creator's own business.
- Only causes the material gives; with none, how this generally works, said as general practice, never as what caused the creator's own result. Advice is given to the reader, never told as how the creator got their own result unless the material says it."""

#: The fixed half of a writer's request, in its system instruction after the JSON contract: one
#: byte-identical text per kind, so the provider caches it whole and the brief carries only this post's own
#: sections. "full": a new post; "faithful": the user's own text kept close (FROM_TEXT's first option);
#: "format": the user's text fixed and laid out. No hook rule, no length ranges, no thread endings: the model
#: chooses them.
_HEADER = "## Writing guidelines"
WRITER_RULES = {
    "full": f"{_HEADER}\n{POST_RULE}\n\n{LAYOUT}\n\n{ANTI_SLOP}\n\n{TRUTHFULNESS}\n\n{MATERIAL_RULES}\n\n{VOICE_RULES}",
    "faithful": f"{_HEADER}\n{BASE_FORMATTING}\n\n{TRUTHFULNESS}",
    "format": f"{_HEADER}\n{_FORMATTING}\n\n{VOICE_RULES}",
    # An edit writer's: the formatting rules (a translation's only these), and the factual-claims rules for a
    # rewrite and a polish ("strengthen the hook" invents as a rewrite does; what its text states is the user's).
    "edit": f"## Formatting guidelines\n{BASE_FORMATTING}",
    "polish": (f"## Factual claims (for what you add or change; what the text already states stays)\n{TRUTHFULNESS}"
               f"\n\n## Formatting guidelines\n{BASE_FORMATTING}\n\n{ADDED_WORDS_SLOP}"),
    "rewrite": (f"## Factual claims\n{TRUTHFULNESS}\n\n## Formatting guidelines\n{LAYOUT}\n- {EMOJI_RULE}\n\n"
                f"{ANTI_SLOP}"),
}

#: The default skill Writing style's instructions (``services.skill_defaults``): the style half of the
#: rules above — layout, emoji and hashtags, the dash and arrow, the clichés — as the user reads and edits it. While
#: it is on and as shipped, every writer keeps :data:`WRITER_RULES` byte for byte; edited, its text stands in for
#: that half; off, the half is gone (:func:`writer_rules`). What stays whatever the user turns off: the facts
#: (TRUTHFULNESS, MATERIAL_RULES), the profile, the language, no markdown (no network renders it), the limits.
WRITING_STYLE_INSTRUCTIONS = """Formatting:
- 1-2 sentences: one line, no line breaks. 3+ sentences: short paragraphs, frequent line breaks.
- Write in sentences. A list only when asked for one, or when the post names separate items (tools, steps of a how-to); then "-", never bullet points.
- Emoji and hashtags only when I, my instructions or my writing profile call for them.

Never in the words you write:
- An em dash (—): use a hyphen "-" instead. Never "→": use "->".
- A lead-in that says nothing or announces the point ("Here's the thing", "Here's what I found", "The best part?", "The part that gets me is..."): say the point.
- A closing line that sums up, generalizes or restates the post as a slogan. A closing question there only to draw comments.
- A contrast with something nobody claimed, in any form: "X isn't A, it's B", "Not A. B.", "..., not A".
- Stock frames: "Myth: X / Truth: Y", "Nobody tells you...", "X is a trap", "X is the Y of Z".
- A forced set of three. A row of fragments for drama ("No X. No Y. Just Z.").
Before you answer, reread the post for these and rewrite each line that has one."""

_NATIVE = ("- Write each language as its native speakers post: natural, spoken phrasing, never a word-for-word carry-over "
           "of English structures.\n- No markdown.")


def _style_section(style: str) -> str:
    """The user's own Writing style, fenced as their saved text is, or "" (turned off)."""
    if not style:
        return ""
    from app.agents.shared.fence import fence

    return ("**Writing style** (the user's own rules for how a post reads; they win over your habits, never over the "
            f"facts, the language, the character limit or the brief's shape):\n{fence('user-writing-style', style)}\n\n")


def style_override(style: str | None) -> str:
    """For a prompt whose fixed text carries :data:`BASE_FORMATTING` (the thread planner's, kept whole for its
    cache): the line that sets those style rules aside under the user's Writing style — "" as shipped (None)."""
    if style is None:
        return ""
    head = ("WRITING STYLE: the user turned off Postory's style rules, so the formatting guidelines' emoji, hashtag, "
            "dash and arrow lines do not bind; the facts, the language and any character limit still do.")
    return f"{head}\n{_style_section(style)}" if style else f"{head}\n\n"


def writer_rules(kind: str, style: str | None = None) -> str:
    """The fixed guidelines of a writer of ``kind`` (:data:`WRITER_RULES`' keys) under the user's Writing style:
    None — the default as shipped (on, unedited, or not read): :data:`WRITER_RULES` itself, so every such writer's
    system text stays one cached prefix; "" — turned off: no style rules of ours; text — their edited rules."""
    if style is None:
        return WRITER_RULES[kind]
    own = _style_section(style)
    core = f"**Formatting:**\n{_NATIVE}"
    return {
        "full": f"{_HEADER}\n{_POST_CORE}\n\n{own}{core}\n\n{TRUTHFULNESS}\n\n{MATERIAL_RULES}\n\n{VOICE_RULES}",
        "faithful": f"{_HEADER}\n{own}{core}\n\n{TRUTHFULNESS}",
        "format": f"{_HEADER}\n{own}{core}\n\n{VOICE_RULES}",
        "edit": f"## Formatting guidelines\n{own}{core}",
        "polish": (f"## Factual claims (for what you add or change; what the text already states stays)\n{TRUTHFULNESS}"
                   f"\n\n## Formatting guidelines\n{own}{core}"),
        "rewrite": f"## Factual claims\n{TRUTHFULNESS}\n\n## Formatting guidelines\n{own}{core}",
    }[kind]
