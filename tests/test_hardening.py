"""Path, Lua and preview settings (see "Configuration" in the README).

None of these need Aseprite: AsepriteCommand and subprocess.Popen are
replaced by recorders, so a test fails before anything would run.
"""
import inspect
import json
import os
import subprocess
import sys

import pytest
from conftest import run

from aseprite_mcp import mcp
from aseprite_mcp.core import fonts as fontlib
from aseprite_mcp.core.commands import AsepriteCommand
from aseprite_mcp.core.paths import PATH_PARAMS, PathError, resolve_in_root
from aseprite_mcp.tools import canvas, export, preview, quality, script

REPO = os.path.join(os.path.dirname(__file__), "..")


@pytest.fixture
def root(tmp_path, monkeypatch):
    """An empty ASEPRITE_MCP_ROOT, with a sibling folder outside it."""
    inside = tmp_path / "root"
    inside.mkdir()
    (tmp_path / "outside").mkdir()
    monkeypatch.setenv("ASEPRITE_MCP_ROOT", str(inside))
    return inside


@pytest.fixture
def lua_calls(monkeypatch):
    """Record Aseprite runs instead of starting Aseprite."""
    calls = []

    def fake(script_content, filename=None):
        calls.append((script_content, filename))
        return True, "OK"

    monkeypatch.setattr(AsepriteCommand, "execute_lua_script", staticmethod(fake))
    monkeypatch.setattr(AsepriteCommand, "execute_lua_script_checked", staticmethod(fake))
    return calls


def registered_tools(**env):
    """Tool names a fresh server registers with the given extra environment."""
    clean = {k: v for k, v in os.environ.items()
             if k not in ("ASEPRITE_MCP_ALLOW_LUA", "ASEPRITE_MCP_ALLOW_PREVIEW")}
    clean.update(env)
    code = ("import json, aseprite_mcp.tools; from aseprite_mcp import mcp; "
            "print(json.dumps([t.name for t in mcp._tool_manager.list_tools()]))")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=clean,
                         capture_output=True, text=True, check=True)
    return set(json.loads(out.stdout))


# ── run_lua_script ────────────────────────────────────────────────────

def test_lua_tool_is_not_registered_by_default():
    names = registered_tools()
    assert "run_lua_script" not in names
    assert "draw_rows" in names


def test_lua_tool_is_registered_when_allowed():
    assert "run_lua_script" in registered_tools(ASEPRITE_MCP_ALLOW_LUA="1")


def test_lua_tool_refuses_when_disabled(root, lua_calls, monkeypatch):
    monkeypatch.delenv("ASEPRITE_MCP_ALLOW_LUA", raising=False)
    out = run(script.run_lua_script('os.execute("echo pwned")'))
    assert "disabled" in out
    assert lua_calls == []


# ── preview server ────────────────────────────────────────────────────

@pytest.fixture
def popen_calls(root, monkeypatch):
    """Record preview server launches; PID files go to the test root."""
    calls = []

    class FakeProc:
        pid = 424242

    def fake(args, **kwargs):
        calls.append(args)
        return FakeProc()

    monkeypatch.setattr(preview.subprocess, "Popen", fake)
    monkeypatch.setattr(preview.tempfile, "gettempdir", lambda: str(root))
    return calls


def test_preview_tools_are_not_registered_by_default():
    names = registered_tools()
    assert "start_preview_server" not in names
    assert "stop_preview_server" not in names


def test_preview_refuses_when_disabled(root, popen_calls, monkeypatch):
    monkeypatch.delenv("ASEPRITE_MCP_ALLOW_PREVIEW", raising=False)
    assert "disabled" in run(preview.start_preview_server(str(root), 58731))
    assert "disabled" in run(preview.stop_preview_server(58731))
    assert popen_calls == []


def test_preview_binds_to_localhost_only(root, popen_calls, monkeypatch):
    monkeypatch.setenv("ASEPRITE_MCP_ALLOW_PREVIEW", "1")
    out = run(preview.start_preview_server(str(root), 58731))
    assert "127.0.0.1" in out
    (args,) = popen_calls
    assert args[args.index("--bind") + 1] == "127.0.0.1"
    assert args[args.index("--directory") + 1] == str(root.resolve())


def test_preview_refuses_a_directory_outside_the_root(root, popen_calls, monkeypatch):
    monkeypatch.setenv("ASEPRITE_MCP_ALLOW_PREVIEW", "1")
    out = run(preview.start_preview_server(str(root.parent / "outside"), 58731))
    assert out.startswith("Invalid directory")
    assert popen_calls == []


# ── allowed root ──────────────────────────────────────────────────────

def test_missing_root_is_refused(monkeypatch, lua_calls):
    monkeypatch.delenv("ASEPRITE_MCP_ROOT", raising=False)
    with pytest.raises(PathError, match="ASEPRITE_MCP_ROOT is not set"):
        resolve_in_root("a.aseprite")
    out = run(canvas.create_canvas(8, 8, "a.aseprite"))
    assert out.startswith("Invalid filename") and "ASEPRITE_MCP_ROOT" in out
    assert lua_calls == []


def test_relative_and_absolute_paths_inside_are_accepted(root):
    expected = str((root / "art" / "a.aseprite").resolve())
    assert resolve_in_root("art/a.aseprite") == expected
    assert resolve_in_root(expected) == expected


def test_absolute_path_outside_is_refused(root):
    with pytest.raises(PathError, match="outside"):
        resolve_in_root(str(root.parent / "outside" / "a.aseprite"))


def test_parent_traversal_is_refused(root):
    with pytest.raises(PathError, match=r"'\.\.'"):
        resolve_in_root("../outside/a.aseprite")
    with pytest.raises(PathError, match=r"'\.\.'"):
        resolve_in_root("art/../a.aseprite")


def test_symlink_escaping_the_root_is_refused(root):
    link = root / "escape"
    try:
        os.symlink(root.parent / "outside", link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            raise
        import _winapi
        try:
            _winapi.CreateJunction(str(root.parent / "outside"), str(link))
        except OSError as e:
            pytest.skip(f"cannot create a symlink or junction here: {e}")
    # "outside" once followed; "cannot resolve" where Windows refuses to follow it.
    with pytest.raises(PathError, match="outside|cannot resolve"):
        resolve_in_root("escape/a.aseprite")


def test_tool_gets_the_resolved_path_inside_the_root(root, lua_calls):
    run(canvas.create_canvas(8, 8, "a.aseprite"))
    (lua, _), = lua_calls
    assert str(root.resolve() / "a.aseprite").replace("\\", "/") in lua


def test_default_path_is_resolved_inside_the_root(root, lua_calls):
    run(canvas.create_canvas(8, 8))
    (lua, _), = lua_calls
    assert str(root.resolve() / "canvas.aseprite").replace("\\", "/") in lua


def test_tool_refuses_outside_paths_before_running(root, lua_calls):
    outside = str(root.parent / "outside" / "a.aseprite")
    assert run(canvas.create_canvas(8, 8, outside)).startswith("Invalid filename")
    (root / "s.aseprite").write_bytes(b"")
    out = run(export.import_image_as_layer(str(root / "s.aseprite"), outside, "ref"))
    assert out.startswith("Invalid image_path")
    assert lua_calls == []


def test_every_tool_with_a_path_parameter_is_guarded():
    unguarded = []
    for tool in mcp._tool_manager.list_tools():
        params = inspect.signature(tool.fn).parameters
        if PATH_PARAMS & params.keys() and not hasattr(tool.fn, "__wrapped__"):
            unguarded.append(tool.name)
    assert unguarded == []


def test_font_path_outside_the_root_is_refused(root):
    fontlib.clear_cache()
    with pytest.raises(fontlib.FontError, match="Font path rejected"):
        fontlib.load_font(str(root.parent / "outside" / "evil.ttf"))


# ── Lua escaping ──────────────────────────────────────────────────────

def test_overlap_pairs_are_escaped():
    lua = quality._parse_overlap_pairs(['a"}} os.execute("calc") --,b'])
    assert lua == '{{"a\\"}} os.execute(\\"calc\\") --","b"}}'


def test_layer_frame_ranges_are_escaped():
    lua = quality._parse_layer_frame_ranges(['x"]={} os.execute("calc") --:1-2'])
    assert lua == '{["x\\"]={} os.execute(\\"calc\\") --"]={{1,2}},}'
