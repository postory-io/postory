"""Link extraction — routes URLs to platform-specific handlers.

The graph pipeline calls ``extract_link_content_impl`` directly (no ADK tool
wrapper; link detection is deterministic code in the CREATE branch).
"""

from app.agents.tools.link_tools.extract import extract_link_content_impl

__all__ = [
    "extract_link_content_impl",
]
