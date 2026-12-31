"""Reading and setting About, and reading the links."""

from pathlib import Path

import pytest
from ai_workspace.threads.v3 import Link, about, links, set_about

TEMPLATE = (
    Path(__file__).resolve().parents[4] / "templates" / "v3" / "thread-template.md"
).read_text(encoding="utf-8")


def test_the_template_text_counts_as_no_about(thread):
    assert about(thread, TEMPLATE) == ""


def test_set_about_writes_only_the_readme(thread, folder, writes):
    assert set_about(thread, "  Short purpose, \\1 and C:\\new.  ") == 5
    assert writes == ["README.md"]
    assert about(thread, TEMPLATE) == "Short purpose, \\1 and C:\\new."


def test_set_about_checks_the_text(thread, refused):
    with refused("ABOUT_EMPTY"):
        set_about(thread, " ")


def test_set_about_refuses_two_about_headings(thread, folder, refused):
    readme = folder / "README.md"
    readme.write_text(readme.read_text() + "\n## About\n\nagain\n")
    with refused("README_UNREADABLE"):
        set_about(thread, "new")


def test_links(thread, folder):
    readme = folder / "README.md"
    text = readme.read_text().replace(
        "**Parent Thread**: None", "**Parent Thread**: [p](../p/README.md)"
    )
    readme.write_text(text)
    assert links(thread) == [Link("Parent", "p", "p", "")]


@pytest.mark.parametrize(
    "call",
    [links, lambda t: about(t, TEMPLATE), lambda t: set_about(t, "x")],
)
def test_a_thread_without_a_readme(thread, folder, refused, call):
    (folder / "README.md").unlink()
    with refused("NO_SUCH_THREAD"):
        call(thread)
