"""Per-turn action tokens for Lumi's stack tools.

The tool plugin in `.opencode/plugins/kiyora` can only reach Kiyora with the token
handed to its process. Each token is bound to one chat request and one mode, so
a tool call cannot outlive its turn or borrow another conversation's scope.
`stop` and `restart` are deliberately not in `TOOL_OPS`: they kill in-flight
work, so the Settings power toggle keeps that decision.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass

TOOL_OPS = frozenset({"status", "doctor", "logs", "start", "free", "retry"})
TOKEN_TTL_S = 2 * 60 * 60

_lock = threading.Lock()
_tokens: dict[str, ActionContext] = {}


@dataclass(frozen=True)
class ActionContext:
    token: str
    mode: str
    admin: bool
    workspace: bool
    session_id: str | None
    request_id: str
    created_at: float


def issue(
    *,
    mode: str,
    admin: bool,
    workspace: bool,
    session_id: str | None,
    request_id: str,
) -> str:
    token = secrets.token_urlsafe(24)
    context = ActionContext(
        token=token,
        mode=mode,
        admin=admin,
        workspace=workspace,
        session_id=session_id,
        request_id=request_id,
        created_at=time.time(),
    )
    with _lock:
        _prune()
        _tokens[token] = context
    return token


def revoke(token: str | None) -> None:
    if not token:
        return
    with _lock:
        _tokens.pop(token, None)


def resolve(token: str | None) -> ActionContext | None:
    if not token:
        return None
    with _lock:
        context = _tokens.get(token)
        if context is None:
            return None
        if time.time() - context.created_at > TOKEN_TTL_S:
            _tokens.pop(token, None)
            return None
        return context


def allows(context: ActionContext, op: str) -> bool:
    """Every mode may run the safe recovery ops; stop/restart never appear."""
    return op in TOOL_OPS and bool(context.request_id)


def _prune() -> None:
    cutoff = time.time() - TOKEN_TTL_S
    for token, context in list(_tokens.items()):
        if context.created_at < cutoff:
            _tokens.pop(token, None)
