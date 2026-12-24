"""One module for each CLI: its manifest rules, settings and file format.

``manifest.py`` calls each module's ``parse`` to turn a raw provider block into
a frozen ``Settings`` value, and ``install.py`` calls its ``render``. The text
formats themselves are written by ``render.py``.
"""
