"""Non-intrusive middleware: never replaces /prompt, only gates it while paused."""

from typing import Callable

from aiohttp import web

from .autopilot_state import AutopilotState


# ComfyUI serves every route twice: the bare path and an /api-prefixed copy
# (server.py add_routes). The bundled frontend's apiURL() always calls the
# prefixed one, so gating "/prompt" alone gated nothing the UI ever hit.
_GATED_PATHS = ("/prompt", "/api/prompt")


def _rejection_message(reasons: tuple[str, ...]) -> str:
    """ComfyUI shows this as an error toast, so it has to say that the job is
    gone and what to do. Resume only lifts a manual pause, so it is only
    promised when that is the sole reason."""
    if reasons == ("Manually paused",):
        return (
            "Smart Queue is paused, this job was not added. "
            "Press Resume and run it again."
        )
    why = "; ".join("by you" if r == "Manually paused" else r for r in reasons)
    detail = f" ({why})" if why else ""
    return (
        f"Smart Queue is paused{detail}, this job was not added. "
        "Run it again once the queue resumes."
    )


def create_queue_middleware(state: AutopilotState, is_enabled: Callable[[], bool]):
    @web.middleware
    async def queue_middleware(request: web.Request, handler):
        if (
            is_enabled()
            and state.effective_paused
            and request.path in _GATED_PATHS
            and request.method == "POST"
        ):
            message = _rejection_message(state.effective_reasons)
            return web.json_response({"error": message}, status=423)
        return await handler(request)

    return queue_middleware
