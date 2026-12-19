""""mugs go on sale Thursday" reached the writer as "Thursday
" in the planner's brief, and two posts printed "Thursday, 2026-11-19".
The writer never puts a YYYY-MM-DD date in a post, whatever form the brief gives it in
(the planner's own date rule was dropped as a duplicate of this one)."""


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_the_writer_never_puts_an_iso_date_in_a_post():
    from app.agents.graph.pipeline.writers import writer_instruction

    writer = _flat(writer_instruction())
    assert "A date in the post is written as people write it in the post's language" in writer
    assert "never as YYYY-MM-DD, even when the brief gives it so" in writer
