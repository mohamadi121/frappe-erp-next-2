"""Pure rule (F-6): the request's confidentiality level applied to the comment thread.

FULL reads and writes everything; MASKED reads only their own comments and may not add;
NONE is denied by the caller before this module is reached.
"""

from asoud_erp.services import comment_visibility

ME = "a@example.com"
OTHER = "b@example.com"
ROWS = [
    {"name": "C-1", "content": "نظر من", "author": ME, "is_mine": True},
    {"name": "C-2", "content": "نظر دیگران", "author": OTHER, "is_mine": False},
    {"name": "C-3", "content": "نظر دوم من", "author": ME, "is_mine": True},
]


def test_full_sees_every_comment_and_may_add() -> None:
    assert comment_visibility.visible_comments("FULL", ME, ROWS) == ROWS
    assert comment_visibility.may_add_comment("FULL") is True


def test_masked_sees_only_their_own_comments() -> None:
    visible = comment_visibility.visible_comments("MASKED", ME, ROWS)
    assert [row["name"] for row in visible] == ["C-1", "C-3"]
    assert all(row["author"] == ME for row in visible)


def test_masked_may_not_add_a_comment() -> None:
    assert comment_visibility.may_add_comment("MASKED") is False


def test_none_sees_nothing_and_may_not_add() -> None:
    assert comment_visibility.visible_comments("NONE", ME, ROWS) == []
    assert comment_visibility.may_add_comment("NONE") is False


def test_empty_and_missing_rows_are_safe() -> None:
    assert comment_visibility.visible_comments("FULL", ME, None) == []
    assert comment_visibility.visible_comments("MASKED", ME, []) == []
    # A row without an author is never treated as the viewer's own.
    assert comment_visibility.visible_comments("MASKED", ME, [{"name": "C-9", "content": "بی‌نویسنده"}]) == []
    assert comment_visibility.visible_comments("MASKED", ME, [{"name": "C-9", "author": None}]) == []


def test_masked_viewer_of_an_empty_thread_sees_nothing() -> None:
    assert comment_visibility.visible_comments("MASKED", ME, [{"name": "C-2", "author": OTHER}]) == []
