"""Verify test configuration disables the per-example Hypothesis deadline.

Hypothesis fails an example that takes more than 200 ms by default, which
measures the load on the machine rather than the code under test.
``tests/conftest.py`` loads one profile for every property test instead.
"""

from hypothesis import settings


def test_the_suite_profile_has_no_deadline() -> None:
    """The active profile is the suite's own, and it sets no deadline.

    The name is checked too because Hypothesis loads a profile without a
    deadline by itself on CI, where the deadline alone would not show that the
    suite's profile had gone. Hypothesis loads a renamed copy of the active
    profile when a command-line option such as ``--hypothesis-verbosity``
    changes one of its settings, so a derived name passes as well.
    """
    assert settings.default is not None, "Hypothesis has no default settings"
    assert settings.default.deadline is None, "a property test can time out"
    name = settings.get_current_profile_name()
    assert name == "repository" or name.startswith("repository-with-"), (
        f"the suite's profile is not active: {name}"
    )
