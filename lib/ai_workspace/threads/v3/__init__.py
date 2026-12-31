"""Schema 3: indexes are tables. No tool uses this yet."""

from ai_workspace.threads.v3.artifacts import (
    change_artifact,
    list_artifact,
    star_artifact,
    unstar_artifact,
)
from ai_workspace.threads.v3.decisions import change_decision, log_decision
from ai_workspace.threads.v3.entries import (
    copy_title,
    find_label,
    find_path,
    list_entries,
    point_at,
    remove_row,
    rename,
)
from ai_workspace.threads.v3.indexes import Changed, Entry
from ai_workspace.threads.v3.layout import create
from ai_workspace.threads.v3.lifecycle import bring_back, retire
from ai_workspace.threads.v3.moving import move
from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.sessions import Saved, save_session
from ai_workspace.threads.v3.table import Row
from ai_workspace.threads.v3.todos import add_todo, order_todos, set_todo_state

__all__ = [
    "Changed",
    "Code",
    "Entry",
    "Row",
    "Saved",
    "ThreadRefused",
    "add_todo",
    "bring_back",
    "change_artifact",
    "change_decision",
    "copy_title",
    "create",
    "find_label",
    "find_path",
    "list_artifact",
    "list_entries",
    "log_decision",
    "move",
    "order_todos",
    "point_at",
    "remove_row",
    "rename",
    "retire",
    "save_session",
    "set_todo_state",
    "star_artifact",
    "unstar_artifact",
]
