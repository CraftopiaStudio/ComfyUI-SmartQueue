"""HTTP endpoints for the Smart Queue panel. Additive only — never overrides
a native ComfyUI route."""

import sqlite3
from dataclasses import asdict
from datetime import datetime, timezone

from aiohttp import web

from .autopilot import AutopilotSettings
from .autopilot_state import AutopilotState
from .continue_registry import list_pending, signal_cancel, signal_continue
from .persistence import (
    clear_history,
    list_history,
    list_queue_items,
    recent_job_durations,
    remove_queue_item,
    rename_queue_item,
    reorder_queue_items,
    save_held_items,
    save_manual_pause,
)
from .queue_hold import (
    QueueHold,
    cancel_queue_item,
    reorder_pending_queue,
    requeue_item_at_back,
)
from .queue_eta import estimate_remaining_seconds
from .queue_hold_sync import sync_queue_hold


def register_routes(
    app: web.Application,
    conn: sqlite3.Connection,
    state: AutopilotState,
    settings: AutopilotSettings,
    queue_hold: QueueHold | None = None,
    prompt_queue=None,
    routes: web.RouteTableDef | None = None,
) -> None:
    def running_prompt_ids() -> set[str]:
        if prompt_queue is None:
            return set()
        try:
            running, _queued = prompt_queue.get_current_queue_volatile()
            return {job[1] for job in running}
        except Exception:
            return set()

    async def get_status(request: web.Request) -> web.Response:
        metrics = state.last_metrics
        # Unfiltered on purpose: the panel's queue list follows its search box,
        # the time left does not.
        eta_seconds = estimate_remaining_seconds(
            list_queue_items(conn),
            running_prompt_ids(),
            recent_job_durations(conn),
            datetime.now(timezone.utc),
        )
        return web.json_response({
            "is_paused": state.effective_paused,
            "reasons": list(state.effective_reasons),
            "manual_paused": state.manual_paused,
            "autopilot_paused": state.is_paused,
            "temp_c": metrics.temp_c if metrics else None,
            "vram_used_mb": metrics.vram_used_mb if metrics else None,
            "vram_total_mb": metrics.vram_total_mb if metrics else None,
            "eta_seconds": eta_seconds,
        })

    async def post_manual_pause(request: web.Request) -> web.Response:
        payload = await request.json()
        paused = bool(payload.get("paused", True))
        state.set_manual_pause(paused)
        # Persisted independently of held_items (spec §29 #11) — held_items
        # is only ever non-empty while something was actually queued during
        # the pause, so it can't cover a pause with nothing in flight.
        save_manual_pause(conn, paused)

        held = released = 0
        if queue_hold is not None and prompt_queue is not None:
            # Shared with the autopilot loop (backend/queue_hold_sync.py) so a
            # pause from either source holds/releases already-queued jobs the
            # same way, on one combined effective_paused edge-trigger rather
            # than each source tracking its own was_paused/now_paused — two
            # independent trackers would double-hold or release too early
            # whenever manual and autopilot pauses overlap (spec §26.2).
            transition, count = sync_queue_hold(conn, state, queue_hold, prompt_queue)
            if transition == "held":
                held = count
            elif transition == "released":
                released = count

        return web.json_response({
            "ok": True,
            "manual_paused": state.manual_paused,
            "held": held,
            "released": released,
        })

    async def get_queue(request: web.Request) -> web.Response:
        items = list_queue_items(
            conn,
            name_contains=request.query.get("name"),
        )
        # queue_tracker never persists a "running" status onto a row (only
        # "pending"/"held") — overlay it here at read time from the live
        # PromptQueue instead, so a currently-executing job's row still
        # shows "pending" in the DB (untouched, no extra write on every
        # tick) but the panel can tell it apart from a job that's actually
        # waiting behind the pause gate.
        running_ids = running_prompt_ids()
        for item in items:
            if item["prompt_id"] in running_ids:
                item["status"] = "running"
        return web.json_response({"items": items})

    async def post_reorder(request: web.Request) -> web.Response:
        payload = await request.json()
        ordered_prompt_ids = payload["ordered_prompt_ids"]
        reorder_queue_items(conn, ordered_prompt_ids)
        if prompt_queue is not None:
            reorder_pending_queue(prompt_queue, ordered_prompt_ids)
        if queue_hold is not None and queue_hold.has_held:
            queue_hold.reorder_held(ordered_prompt_ids)
            save_held_items(conn, queue_hold.items)
        return web.json_response({"ok": True})

    async def post_rename(request: web.Request) -> web.Response:
        payload = await request.json()
        name = str(payload.get("name", "")).strip()
        if not name:
            return web.json_response({"error": "name must not be blank"}, status=400)
        rename_queue_item(conn, prompt_id=payload["prompt_id"], name=name)
        return web.json_response({"ok": True})

    async def post_cancel(request: web.Request) -> web.Response:
        payload = await request.json()
        prompt_ids = payload.get("prompt_ids", [])
        requeue = bool(payload.get("requeue", False))
        cancelled = requeued = 0
        if prompt_queue is not None:
            held_ids = {item[1] for item in queue_hold.items} if queue_hold is not None else set()
            running_ids = {item[1] for item in prompt_queue.get_current_queue_volatile()[0]}
            for prompt_id in prompt_ids:
                item = cancel_queue_item(prompt_queue, prompt_id)
                if item is None:
                    # Not in the real pending queue. Never touch a genuinely
                    # running job (matches "never interrupt a running job").
                    # A held job is prunable though: it can't be reached via
                    # cancel_queue_item (manual pause owns it, per §14) but
                    # the panel still offers Cancel on those rows, so handle
                    # it against QueueHold directly instead of silently
                    # no-oping (spec §26.2). Otherwise it's an orphan: a
                    # tracked row whose underlying ComfyUI job is gone for
                    # good (e.g. ComfyUI was restarted while it was in
                    # flight) — remove the stale row so it doesn't sit stuck
                    # in "pending" forever.
                    if prompt_id in running_ids:
                        continue
                    if prompt_id in held_ids:
                        if queue_hold is None:
                            continue
                        if requeue:
                            if queue_hold.requeue_held_at_back(prompt_id):
                                save_held_items(conn, queue_hold.items)
                                cancelled += 1
                                requeued += 1
                        elif queue_hold.cancel_held(prompt_id) is not None:
                            save_held_items(conn, queue_hold.items)
                            remove_queue_item(conn, prompt_id=prompt_id)
                            cancelled += 1
                        continue
                    remove_queue_item(conn, prompt_id=prompt_id)
                    cancelled += 1
                    continue
                cancelled += 1
                if requeue:
                    requeue_item_at_back(prompt_queue, item)
                    requeued += 1
                else:
                    remove_queue_item(conn, prompt_id=prompt_id)
        return web.json_response({"cancelled": cancelled, "requeued": requeued})

    async def get_history(request: web.Request) -> web.Response:
        items = list_history(
            conn,
            name_contains=request.query.get("name"),
        )
        return web.json_response({"items": items})

    async def post_clear_history(request: web.Request) -> web.Response:
        return web.json_response({"cleared": clear_history(conn)})

    async def get_settings(request: web.Request) -> web.Response:
        return web.json_response(asdict(settings))

    async def post_settings(request: web.Request) -> web.Response:
        payload = await request.json()
        settings.update_from_dict(payload)
        return web.json_response({"ok": True})

    async def post_continue(request: web.Request) -> web.Response:
        prompt_id = request.match_info["prompt_id"]
        signal_continue(prompt_id)
        return web.json_response({"ok": True})

    async def post_cancel_wait(request: web.Request) -> web.Response:
        prompt_id = request.match_info["prompt_id"]
        signal_cancel(prompt_id)
        return web.json_response({"ok": True})

    async def get_pending_waits(request: web.Request) -> web.Response:
        return web.json_response({"items": list_pending()})

    # (method, path, handler) rather than direct app.router calls: ComfyUI
    # builds the /api-prefixed copy of every route by iterating
    # PromptServer.instance.routes (server.py add_routes), which runs after
    # custom nodes load — so registering into that table gets both the bare
    # path the bundled JS uses and the prefixed one a reverse proxy or the
    # frontend dev server needs. `routes=None` keeps the plain-app behaviour
    # the tests rely on.
    definitions = [
        ("GET", "/smart_queue/status", get_status),
        ("GET", "/smart_queue/queue", get_queue),
        ("POST", "/smart_queue/reorder", post_reorder),
        ("GET", "/smart_queue/history", get_history),
        ("POST", "/smart_queue/clear_history", post_clear_history),
        ("GET", "/smart_queue/settings", get_settings),
        ("POST", "/smart_queue/settings", post_settings),
        ("POST", "/smart_queue/continue/{prompt_id}", post_continue),
        ("POST", "/smart_queue/cancel_wait/{prompt_id}", post_cancel_wait),
        ("GET", "/smart_queue/pending_waits", get_pending_waits),
        ("POST", "/smart_queue/manual_pause", post_manual_pause),
        ("POST", "/smart_queue/rename", post_rename),
        ("POST", "/smart_queue/cancel", post_cancel),
    ]
    for method, path, handler in definitions:
        if routes is None:
            # aiohttp's RouteDef.register dispatches GET to add_get, which also
            # registers HEAD; go through the same shortcuts so a plain app gets
            # the identical routes ComfyUI's table produces.
            getattr(app.router, "add_" + method.lower())(path, handler)
        else:
            routes.route(method, path)(handler)
