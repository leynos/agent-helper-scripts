#!/usr/bin/env python3
"""Interpret the explicit states a confirmation cell or field can state."""

from __future__ import annotations

from review_index_types import PENDING, UNAVAILABLE


def confirmation_state_text(text: str) -> str | None:
    """Return the explicit pending or unavailable state a cell states.

    Parameters
    ----------
    text : str
        Confirmation cell or auxiliary confirmation field.

    Returns
    -------
    str | None
        ``pending`` when the text starts with that word, ``unavailable`` for
        an empty cell, a dash or the word ``unavailable``, and None when the
        text is some other form the caller must parse as a response URL.
    """
    lowered = text.strip().casefold()
    if lowered.startswith(PENDING):
        return PENDING
    if not lowered or lowered in {"-", UNAVAILABLE}:
        return UNAVAILABLE
    return None