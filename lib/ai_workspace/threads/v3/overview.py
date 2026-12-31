"""What a thread is about and which threads it is linked to, from its README."""

from ai_workspace.threads.v3.header import Link, parse_links
from ai_workspace.threads.v3.readme import checked_about, section, with_about
from ai_workspace.threads.v3.thread import README, Thread, readme_of


def _readme(thread: Thread) -> str:
    content = readme_of(thread.storage, thread.root).content
    assert content is not None  # `readme_of` refuses a README that isn't text
    return content


def links(thread: Thread) -> list[Link]:
    return parse_links(_readme(thread))


def about(thread: Thread, template: str) -> str:
    """The About section, or "" while it holds the text of the README `template`."""
    found = section(_readme(thread), "About")
    return "" if found == section(template, "About") else found


def set_about(thread: Thread, text: str) -> int:
    """Replace the About section. The result is the number of words in it."""
    with thread.changing(README) as docs:
        text = checked_about(text)
        readme = readme_of(docs, thread.root)
        assert readme.content is not None  # `readme_of` refuses a README that isn't text
        changed = with_about(readme.content, text)
        if changed != readme.content:
            docs.write(thread.key(README), changed, readme.version)
    return len(text.split())
