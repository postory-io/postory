"""Tools a connected client may still call from its cached catalog after they left this server.

None here: every name this server never had is fastmcp's plain "Unknown tool". An edition whose tools moved
elsewhere lays its own module over this one and answers where each went.
"""

from __future__ import annotations

from typing import Any, Optional

from fastmcp.exceptions import ToolError

#: The ``error_code`` a call of a moved tool is logged under.
ERROR_TYPE = "moved_tool"


def moved_tool_error(tool: Any) -> Optional[ToolError]:
    """The answer to a call of a tool that moved away, else ``None``."""
    return None
