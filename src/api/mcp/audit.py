"""Server-side audit decorators for MCP tools and resources."""

from __future__ import annotations

import asyncio
import functools
import inspect
import logging
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ResourceError, ToolError
from pydantic import BaseModel

from src.core.config import Settings, storage_path, storage_uri
from src.core.errors import BackendError, EvoSkillError, NotFoundError, ValidationError
from src.db.models.audit import AuditLog
from src.db.repos import Repositories
from src.schemas.common import RiskLevel
from src.services.safety import requires_approval, risk_of

logger = logging.getLogger("src.api.mcp.server")


@dataclass
class _AuditState:
    """Mutable per-call audit state managed solely by the server tool boundary."""

    risk_level: RiskLevel
    approved: bool | None
    session_id: UUID | None = None
    persisted: bool = False
    _persist_fn: Callable[[dict[str, Any] | None, str | None], None] | None = None

    def flush_before_commit(self, result: dict[str, Any]) -> None:
        """Persist the audit log prior to committing a publish mutation."""
        if self._persist_fn is not None and not self.persisted:
            self._persist_fn(result, None)


_CURRENT_AUDIT: ContextVar[_AuditState | None] = ContextVar(
    "_evoskill_current_audit",
    default=None,
)


def current_audit() -> _AuditState | None:
    """Return the audit state of the MCP tool call currently executing, if any."""
    return _CURRENT_AUDIT.get()


def _to_json_value(value: Any) -> Any:
    if isinstance(value, (tuple, list)):
        return [_to_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _to_json_value(v) for k, v in value.items()}
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return value


def _resolve_client_name(server: FastMCP, ctx: Context | None) -> str:
    try:
        active_ctx = ctx if ctx is not None else server.get_context()
        session = active_ctx.session
        client_params = getattr(session, "client_params", None)
        client_info = (
            getattr(client_params, "clientInfo", None) if client_params is not None else None
        )
        name = getattr(client_info, "name", None) if client_info is not None else None
        if isinstance(name, str) and name.strip():
            return name.strip()
    except Exception:
        pass
    return "unknown"


def _resolve_session_id(
    repo: Repositories,
    settings: Settings,
    storage_root: Path,
    arguments: dict[str, Any],
) -> UUID | None:
    raw_sid = arguments.get("session_id")
    if isinstance(raw_sid, str) and raw_sid.strip():
        try:
            sid = UUID(raw_sid.strip())
            return repo.get_session(sid).session_id
        except (ValueError, EvoSkillError):
            return None

    raw_uri = arguments.get("query_uri")
    if isinstance(raw_uri, str) and raw_uri.strip():
        try:
            query_path = storage_path(raw_uri, settings)
            canonical_uri = storage_uri(query_path.relative_to(storage_root).as_posix())
            session = repo.find_session_by_image_uri(canonical_uri)
            return session.session_id if session is not None else None
        except (ValueError, EvoSkillError):
            return None

    return None


def structured_error(exc: ValidationError | NotFoundError) -> dict[str, Any]:
    """The ``structured`` error-style result for a bad argument (``mcp_error_style``)."""
    return {
        "ok": False,
        "error": "not_found" if isinstance(exc, NotFoundError) else "invalid_argument",
        "field": exc.field,
        "allowed": exc.allowed,
        "hint": str(exc),
    }


def mcp_resource_boundary[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """Convert EvoSkillError into an MCP ResourceError at a single shared boundary."""

    @functools.wraps(fn)
    def _wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return fn(*args, **kwargs)
        except EvoSkillError as exc:
            logger.warning(
                "MCP resource %s failed (%s): %s", fn.__name__, type(exc).__name__, exc
            )
            raise ResourceError(f"{type(exc).__name__}: {exc}") from exc

    return _wrapper


def make_audited_tool_boundary(
    server: FastMCP,
    repo: Repositories,
    settings: Settings,
) -> Callable[[Callable[..., Awaitable[Any]]], Callable[..., Awaitable[Any]]]:
    """Build the decorator enforcing single server-side audit logging for every MCP tool.

    With ``settings.mcp_error_style == "structured"`` a ValidationError / NotFoundError becomes
    a normal ``structured_error`` result instead of an MCP tool error (still audited as an error).
    """
    storage_root = settings.storage_dir.resolve()
    structured_errors = settings.mcp_error_style == "structured"

    def _audited_tool_boundary[**P, R](
        fn: Callable[P, Awaitable[R]],
    ) -> Callable[P, Awaitable[R]]:
        """Enforce single server-side audit logging and EvoSkillError->ToolError conversion."""
        sig = inspect.signature(fn)
        tool_name = fn.__name__

        @functools.wraps(fn)
        async def _wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()
            ctx_arg: Context | None = None
            serialized_args: dict[str, Any] = {}
            for param_name, param_value in bound.arguments.items():
                if param_name == "ctx" or isinstance(param_value, Context):
                    if isinstance(param_value, Context):
                        ctx_arg = param_value
                    continue
                serialized_args[param_name] = _to_json_value(param_value)

            base_risk = risk_of(tool_name)
            is_approval_gated = requires_approval(base_risk)
            router_backend = _resolve_client_name(server, ctx_arg)
            session_id = _resolve_session_id(repo, settings, storage_root, serialized_args)
            state = _AuditState(
                risk_level=base_risk,
                approved=False if is_approval_gated else None,
                session_id=session_id,
            )

            def _persist(
                result_payload: dict[str, Any] | None,
                error_msg: str | None,
            ) -> None:
                if state.persisted:
                    return
                trace: dict[str, Any] = {
                    "tool": tool_name,
                    "arguments": serialized_args,
                }
                if error_msg is not None:
                    trace["error"] = error_msg
                else:
                    trace["result"] = result_payload
                log = AuditLog(
                    audit_id=uuid4(),
                    session_id=state.session_id,
                    skill_id=None,
                    router_backend=router_backend,
                    risk_level=state.risk_level,
                    approved=state.approved,
                    tool_trace=trace,
                    created_at=datetime.now(UTC),
                )
                try:
                    repo.add_audit_log(log)
                    state.persisted = True
                except Exception as audit_exc:
                    state.persisted = True
                    if is_approval_gated and error_msg is None:
                        logger.error(
                            "Audit log write failed for L2 tool %s; aborting: %s",
                            tool_name,
                            audit_exc,
                        )
                        raise BackendError(
                            f"Failed to record audit log for {tool_name}: {audit_exc}"
                        ) from audit_exc
                    logger.error(
                        "Failed to record audit log for tool %s: %s",
                        tool_name,
                        audit_exc,
                    )

            state._persist_fn = _persist
            token = _CURRENT_AUDIT.set(state)
            try:
                result = await fn(*args, **kwargs)
            except EvoSkillError as exc:
                err_msg = f"{type(exc).__name__}: {exc}"
                logger.warning("MCP tool %s failed (%s): %s", tool_name, type(exc).__name__, exc)
                _persist(None, err_msg)
                if structured_errors and isinstance(exc, (ValidationError, NotFoundError)):
                    return cast(R, structured_error(exc))
                raise ToolError(err_msg) from exc
            except asyncio.CancelledError as exc:
                err_msg = f"CancelledError: {exc}" if str(exc) else "CancelledError"
                logger.warning("MCP tool %s cancelled: %s", tool_name, err_msg)
                if is_approval_gated and not state.persisted:
                    state.approved = False
                _persist(None, err_msg)
                raise
            except Exception as exc:
                err_msg = f"{type(exc).__name__}: {exc}"
                logger.error("MCP tool %s raised unexpected error: %s", tool_name, err_msg)
                _persist(None, err_msg)
                raise ToolError(err_msg) from exc
            else:
                try:
                    _persist(_to_json_value(result), None)
                except EvoSkillError as exc:
                    raise ToolError(f"{type(exc).__name__}: {exc}") from exc
                return result
            finally:
                _CURRENT_AUDIT.reset(token)

        return _wrapper

    return _audited_tool_boundary
