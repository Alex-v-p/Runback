"""The made-up history of the demo library."""

from runback.activity.words.base import Line, Words, words_for


@words_for("demo.history_made", kind="preparing")
def demo_history_made(_line: Line) -> Words:
    return Words("Added a made-up history to the demo library")
