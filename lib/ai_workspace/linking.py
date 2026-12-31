"""Linking two threads as parent and child, or as related, and unlinking them.

This is for schema 3, and no tool uses it yet. A link is a line in the README of
each thread, so both READMEs are held together while they are written.
"""

from dataclasses import dataclass

from mddb import Documents, Storage

from ai_workspace.catalog import SCHEMA, schema_of, thread_at
from ai_workspace.threads.v3.header import (
    Role,
    add_link,
    parent_text,
    parse_links,
    remove_link,
)
from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.thread import README, Thread, exists, holding, readme_of
from ai_workspace.workspace import names_one_directory

# What this thread is to the other one, by what the other one is to this one.
_OPPOSITE: dict[Role, Role] = {"Parent": "Child", "Child": "Parent", "Related": "Related"}


@dataclass(frozen=True)
class Unlinked:
    """What `unlink` removed."""

    other: str | None  # None for a Parent line that named no thread
    other_unchanged: str = ""  # the code that says why only one README changed


def link(storage: Storage, name: str, role: Role, other: str) -> None:
    """Record on both sides that the thread `other` is the `role` of `name`.

    Both have to be live threads of schema 3. A link that only one side has is
    completed.
    """
    thread, there = thread_at(storage, name), thread_at(storage, other)
    if name == other:
        raise ThreadRefused(Code.LINK_TO_ITSELF, thread=name)
    sides: tuple[tuple[Thread, str, Role, str], ...] = (
        (thread, name, role, other),
        (there, other, _OPPOSITE[role], name),
    )

    with holding(storage, [thread.key(README), there.key(README)]) as docs:
        for of in (name, other):
            if wrong := _wrong_schema(docs, of):
                raise wrong

        changes: list[tuple[str, str, str]] = []
        for side, of, its_role, to in sides:
            text, version = _readme(docs, side)
            parent = parent_text(text) if its_role == "Parent" else ""
            if parent and not _has(text, its_role, to):
                raise ThreadRefused(Code.HAS_PARENT, thread=of, parent=parent)
            changed = add_link(text, its_role, to)
            if changed != text:
                changes.append((side.key(README), changed, version))
        for change in changes:
            docs.write(*change)


def unlink(storage: Storage, name: str, role: Role, other: str | None = None) -> Unlinked:
    """Remove the link that says the thread `other` is the `role` of `name`.

    `other` may be left out for `Parent`. The thread `name` has to be a live
    thread of schema 3. If the other one is gone, archived or of another schema,
    only the README of `name` changes.
    """
    thread = thread_at(storage, name)
    if name == other:
        raise ThreadRefused(Code.LINK_TO_ITSELF, thread=name)
    find_parent = role == "Parent" and other is None
    if find_parent:
        # Its README has to be held too, so it is found before locking.
        other = _parent_of(_readme(storage, thread)[0], name)
    there = None if other is None else thread_at(storage, other)

    keys = [thread.key(README)]
    # A thread that is gone has no README to hold.
    held = there is not None and exists(storage, there.key(README))
    if there is not None and held:
        keys.append(there.key(README))

    with holding(storage, keys) as docs:
        if wrong := _wrong_schema(docs, name):
            raise wrong
        text, version = _readme(docs, thread)
        if find_parent and _parent_of(text, name) != other:
            raise ThreadRefused(Code.STALE, files=[README])

        changes: list[tuple[str, str, str]] = []
        unchanged = ""
        if _has(text, role, other):
            changes.append((thread.key(README), remove_link(text, role, other), version))
        if there is not None and other is not None:
            if not held:
                unchanged = str(Code.NO_SUCH_THREAD)
            elif wrong := _wrong_schema(docs, other):
                unchanged = str(wrong.code)
            else:
                theirs, its_version = _readme(docs, there)
                opposite = _OPPOSITE[role]
                if _has(theirs, opposite, name):
                    changed = remove_link(theirs, opposite, name)
                    changes.append((there.key(README), changed, its_version))
        if not changes:
            raise ThreadRefused(Code.NOT_LINKED, thread=name, other=other)
        for change in changes:
            docs.write(*change)
    return Unlinked(other, unchanged)


def _wrong_schema(docs: Documents, name: str) -> ThreadRefused | None:
    """Why the links of a live thread can't be changed, going by its schema."""
    schema = schema_of(docs, name)
    if schema == SCHEMA:
        return None
    if schema is None:
        return ThreadRefused(Code.UNREADABLE_SCHEMA, thread=name)
    code = Code.SCHEMA_TOO_NEW if schema > SCHEMA else Code.NEEDS_MIGRATION
    return ThreadRefused(code, thread=name, schema=schema)


def _readme(docs: Documents, thread: Thread) -> tuple[str, str]:
    """The text of the README and its version."""
    readme = readme_of(docs, thread.root)
    assert readme.content is not None  # `readme_of` refuses a README that isn't text
    return readme.content, readme.version


def _has(text: str, role: Role, other: str | None) -> bool:
    """Whether the README text holds what removing this link would take out."""
    if role == "Parent" and other is None:
        return bool(parent_text(text))
    return other is not None and any(
        found.role == role and found.name == other for found in parse_links(text)
    )


def _parent_of(text: str, name: str) -> str | None:
    """The other thread that the Parent line of `name` links to, if it names one."""
    return next(
        (
            found.name
            for found in parse_links(text)
            if found.role == "Parent"
            and found.name is not None
            and found.name != name
            and names_one_directory(found.name)
        ),
        None,
    )
