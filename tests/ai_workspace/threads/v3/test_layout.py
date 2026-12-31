"""The templates a schema 3 thread starts from."""

import ast
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[4]
SERVER = REPO / "skills" / "threads" / "scripts" / "mcp_server.py"
TEMPLATES = sorted((REPO / "templates" / "v3").glob("*.md"))


def _tool_names() -> set[str]:
    """The functions that `mcp_server.py` decorates with `@mcp.tool()`."""
    return {
        node.name
        for node in ast.walk(ast.parse(SERVER.read_text(encoding="utf-8")))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and any(ast.unparse(d) == "mcp.tool()" for d in node.decorator_list)
    }


def test_there_are_four_templates():
    assert [path.name for path in TEMPLATES] == [
        "decision-template.md",
        "thread-session-template.md",
        "thread-template.md",
        "todo-template.md",
    ]


def test_no_template_names_a_tool():
    tools = _tool_names()
    assert "save_session" in tools
    for path in TEMPLATES:
        text = path.read_text(encoding="utf-8")
        named = [tool for tool in tools if re.search(rf"\b{tool}\b", text)]
        assert not named, f"{path.name} names {named}"


@pytest.mark.parametrize("name", ["todo-template.md", "decision-template.md"])
def test_state_is_left_to_the_index(name):
    assert "state:" not in (REPO / "templates" / "v3" / name).read_text(encoding="utf-8")


def test_the_session_template_has_the_fields_a_save_writes():
    text = (REPO / "templates" / "v3" / "thread-session-template.md").read_text(
        encoding="utf-8"
    )
    for field in ("title", "date", "summary", "keywords"):
        assert re.search(rf"(?m)^{field}: ", text), field
