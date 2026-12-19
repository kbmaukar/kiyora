"""Compatibility module for the legacy ``kiyora-wsl lumi`` command."""

from .kira_cli import LandError, land, list_workspaces, main, resolve_clone

__all__ = ["LandError", "land", "list_workspaces", "main", "resolve_clone"]


if __name__ == "__main__":
    raise SystemExit(main())
