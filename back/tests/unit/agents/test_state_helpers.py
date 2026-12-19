"""state_helpers: the selected-account line.

Pure logic — no DB/network, safe against the shared dev DB.
"""

from app.agents.shared.state_helpers import build_selected_account_line

def test_studio_selected_account_is_factual():
    state = {
        "surface": "posts", "social_connection_id": "connection-1",
        "social_connection_platform": "threads",
        "social_connection_username": "user_demo42",
    }
    assert "Threads (@user_demo42)" in build_selected_account_line(state)


def test_selected_account_handles_missing_username_and_no_selection():
    state = {"social_connection_id": "connection-1", "social_connection_platform": "threads"}
    line = build_selected_account_line(state)
    assert "Selected account: Threads" in line and "@" not in line
    state["social_connection_id"] = None
    assert "none selected" in build_selected_account_line(state)
