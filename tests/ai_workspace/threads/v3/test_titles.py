"""The frontmatter block and title of a file's text."""

import pytest
from ai_workspace.threads.v3.titles import FileTitle, split_block, title_in


@pytest.mark.parametrize(
    ("text", "block", "rest"),
    [
        ("---\ntitle: a\n---\n# A\n", "---\ntitle: a\n---\n", "# A\n"),
        ("---\r\ntitle: a\r\n---\r\n# A\r\n", "---\r\ntitle: a\r\n---\r\n", "# A\r\n"),
        ("\ufeff---\ntitle: a\n---\n", "\ufeff---\ntitle: a\n---\n", ""),
        ("---\n---", "---\n---", ""),
        ("# A\n---\n", "", "# A\n---\n"),
        ("---\ntitle: a\n# A\n", "", "---\ntitle: a\n# A\n"),
        ("", "", ""),
    ],
)
def test_the_block_and_the_rest(text, block, rest):
    assert split_block(text) == (block, rest)


@pytest.mark.parametrize(
    ("line", "title"),
    [
        ("title: Fix the login page", "Fix the login page"),
        ("title: 2027", "2027"),
        ('title: "Fix login #12"', "Fix login #12"),
        ("title: 'Fix login #12'", "Fix login #12"),
        ('title: "Quoted" # a comment', "Quoted"),
        ("title: C#", "C#"),
    ],
)
def test_the_title_of_a_file(line, title):
    assert title_in(f"---\n{line}\n---\n# Body\n") == FileTitle(title)


@pytest.mark.parametrize(
    ("block", "problem"),
    [
        ("title: Fix login #12", "TITLE_UNQUOTED_HASH"),
        ("title: a|b", "UNREPRESENTABLE"),
        ('title: "two\\nlines"', "UNREPRESENTABLE"),
        ("title: [unclosed", "FRONTMATTER_UNPARSEABLE"),
    ],
)
def test_a_title_that_cannot_be_used(block, problem):
    assert title_in(f"---\n{block}\n---\n") == FileTitle(None, problem)


@pytest.mark.parametrize(
    "text",
    [
        None,
        "# No block\n",
        "---\ntitle: never closed\n",
        "---\nother: x\n---\n",
        "---\ntitle:\n---\n",
        '---\ntitle: ""\n---\n',
        "---\ntitle: [Todo Title]\n---\n",
        "---\ntitle: {a: b}\n---\n",
    ],
)
def test_a_file_without_a_title(text):
    assert title_in(text) == FileTitle(None)
