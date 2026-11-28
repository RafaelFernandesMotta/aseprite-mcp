"""Confine every file path a tool reads or writes to ASEPRITE_MCP_ROOT.

A tool argument can come from a prompt the agent read, so paths are not
trusted: each one is resolved (following symlinks) and must land inside the
allowed root. Relative paths are taken relative to the root, not to the
server's working directory.
"""
import functools
import inspect
import os
from pathlib import Path

ROOT_ENV = "ASEPRITE_MCP_ROOT"

# Tool parameters that name a file or directory.
PATH_PARAMS = frozenset({
    "filename",
    "output_filename",
    "source_filename",
    "target_filename",
    "image_path",
    "output_directory",
    "data_filename",
    "directory",
})


class PathError(ValueError):
    """Raised for a path outside the allowed root, or when no root is set."""


def env_flag(name: str) -> bool:
    """True when the environment variable is set to exactly "1"."""
    return os.getenv(name, "") == "1"


def allowed_root() -> Path:
    """The resolved ASEPRITE_MCP_ROOT directory."""
    value = os.getenv(ROOT_ENV, "").strip()
    if not value:
        raise PathError(
            f"{ROOT_ENV} is not set: set it to the folder this server may read and write"
        )
    try:
        root = Path(value).resolve()
    except OSError as e:
        raise PathError(f"cannot resolve {ROOT_ENV}: {e}") from e
    if not root.is_dir():
        raise PathError(f"{ROOT_ENV} is not a directory: {root}")
    return root


def resolve_in_root(path: str) -> str:
    """Resolve `path` and return it as an absolute string inside the root.

    Raises PathError for a `..` component, when the path cannot be
    resolved, or when the resolved path (after following symlinks) is
    outside ASEPRITE_MCP_ROOT.
    """
    root = allowed_root()
    if ".." in path.replace("\\", "/").split("/"):
        raise PathError("parent directory traversal ('..') is not allowed")
    try:
        resolved = (root / path).resolve()
    except OSError as e:  # e.g. a link Windows refuses to follow: fail closed
        raise PathError(f"cannot resolve {path}: {e}") from e
    if not resolved.is_relative_to(root):
        raise PathError(f"{path} is outside {ROOT_ENV} ({root})")
    return str(resolved)


def guard_paths(fn):
    """Wrap an async tool so its path arguments are confined to the root.

    Each non-empty argument named in PATH_PARAMS is replaced with its
    resolved absolute path; a rejected path returns an error message
    instead of running the tool.
    """
    sig = inspect.signature(fn)
    guarded = PATH_PARAMS & sig.parameters.keys()
    if not guarded:
        return fn

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        bound = sig.bind(*args, **kwargs)
        bound.apply_defaults()  # a default path such as "canvas.aseprite" too
        for name in guarded:
            value = bound.arguments.get(name)
            if isinstance(value, str) and value:
                try:
                    bound.arguments[name] = resolve_in_root(value)
                except PathError as e:
                    return f"Invalid {name}: {e}"
        return await fn(*bound.args, **bound.kwargs)

    return wrapper
