"""What a Postory account and the user's own copy of Postory say to each other.

The same code runs on both sides: ``journal`` knows what changed here, ``documents`` writes a record
down for the other side and ``writing`` puts one that came from there into this database. Who is who
(ids, conflicts, files) is the copy's work alone: ``services/cloud_link``.
"""
