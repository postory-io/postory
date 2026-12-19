"""Postory's backend.

The open core is complete on its own. A private edition may lay its own modules over it:
see ``app.edition``.
"""

from app.edition import lay_overlay

lay_overlay()
