"""Мини-сервер, изображающий MAX Bot API. Нужен для тестов без токена.

Реализованы только те методы, которые использует бот:
  GET  /me
  GET  /updates
  POST /messages
  PUT  /messages
  POST /answers
  GET  /chats/{id}/members/admins
  PATCH /me/commands
  POST /uploads + PUT на выданный URL
"""

from __future__ import annotations

import asyncio
import itertools
from typing import Any

from aiohttp import web


class MockMaxServer:
    """Управляемый фейковый MAX: складывает присланное в списки."""

    def __init__(self) -> None:
        self.sent_messages: list[dict[str, Any]] = []
        self.edited_messages: list[dict[str, Any]] = []
        self.answers: list[dict[str, Any]] = []
        self.actions: list[dict[str, Any]] = []
        self.commands: list[dict[str, str]] = []
        self.uploads: list[str] = []
        self.admins: list[dict[str, Any]] = [{"user_id": 1, "name": "Админ"}]
        # Пользователи, которым бот не может писать в личку (как в реальном MAX)
        self.fail_user_ids: set[int] = set()
        self.updates_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.marker = itertools.count(1)
        self.mid_counter = itertools.count(1000)
        self._runner: web.AppRunner | None = None
        self.port: int = 0

    # --- построение ---

    def build_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/me", self._me)
        app.router.add_patch("/me/commands", self._set_commands)
        app.router.add_get("/updates", self._updates)
        app.router.add_post("/messages", self._send_message)
        app.router.add_put("/messages", self._edit_message)
        app.router.add_delete("/messages", self._delete_message)
        app.router.add_post("/answers", self._answer_callback)
        app.router.add_get("/chats/{chat_id}/members/admins", self._chat_admins)
        app.router.add_post("/chats/{chat_id}/actions", self._chat_action)
        app.router.add_post("/uploads", self._uploads_request)
        app.router.add_put("/upload/{upload_id}", self._upload_put)
        return app

    async def start(self) -> str:
        app = self.build_app()
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        server = self._runner.addresses[0]
        self.port = server[1]
        return f"http://127.0.0.1:{self.port}"

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    # --- обработчики ---

    async def _me(self, request: web.Request) -> web.Response:
        return web.json_response(
            {"user_id": 999, "name": "MR Task Bot", "username": "mr_task_bot", "is_bot": True}
        )

    async def _set_commands(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.commands = list(body.get("commands") or [])
        return web.json_response({"success": True})

    async def _updates(self, request: web.Request) -> web.Response:
        timeout = float(request.query.get("timeout", 30))
        updates: list[dict[str, Any]] = []
        try:
            first = await asyncio.wait_for(self.updates_queue.get(), timeout=min(timeout, 1.0))
            updates.append(first)
        except asyncio.TimeoutError:
            pass
        while not self.updates_queue.empty():
            updates.append(self.updates_queue.get_nowait())
        return web.json_response({"updates": updates, "marker": next(self.marker)})

    async def _send_message(self, request: web.Request) -> web.Response:
        body = await request.json()
        user_id_raw = request.query.get("user_id")
        if user_id_raw is not None and int(user_id_raw) in self.fail_user_ids:
            return web.json_response(
                {"code": "dialog.not_found", "message": "Диалог с пользователем не начат"}, status=403
            )
        record = {
            "chat_id": request.query.get("chat_id"),
            "user_id": user_id_raw,
            "text": body.get("text"),
            "attachments": body.get("attachments"),
            "format": body.get("format"),
            "mid": f"mid-{next(self.mid_counter)}",
        }
        self.sent_messages.append(record)
        return web.json_response(
            {
                "message": {
                    "body": {"mid": record["mid"], "text": record["text"]},
                    "recipient": {"chat_id": record["chat_id"]},
                    "timestamp": 0,
                }
            }
        )

    async def _edit_message(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.edited_messages.append({"message_id": request.query.get("message_id"), **body})
        return web.json_response({"success": True})

    async def _delete_message(self, request: web.Request) -> web.Response:
        return web.json_response({"success": True})

    async def _answer_callback(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.answers.append({"callback_id": request.query.get("callback_id"), **body})
        return web.json_response({"success": True})

    async def _chat_admins(self, request: web.Request) -> web.Response:
        return web.json_response({"members": self.admins})

    async def _chat_action(self, request: web.Request) -> web.Response:
        """«Печатает…» и прочие действия в чате."""
        body = await request.json()
        self.actions.append({"chat_id": request.match_info["chat_id"], **body})
        return web.json_response({"success": True})

    async def _uploads_request(self, request: web.Request) -> web.Response:
        upload_id = f"up-{len(self.uploads) + 1}"
        self.uploads.append(upload_id)
        return web.json_response({"url": f"http://127.0.0.1:{self.port}/upload/{upload_id}"})

    async def _upload_put(self, request: web.Request) -> web.Response:
        data = await request.post()
        field = data.get("data")
        size = len(field.file.read()) if field is not None else 0
        return web.json_response({"token": f"file-token-{request.match_info['upload_id']}", "size": size})

    # --- управление из тестов ---

    async def push_update(self, update: dict[str, Any]) -> None:
        await self.updates_queue.put(update)


def make_message_update(
    text: str,
    chat_id: int = 100,
    user_id: int = 1,
    first_name: str = "Иван",
    username: str | None = "ivan",
    chat_type: str = "chat",
    mid: str = "mid-1",
) -> dict[str, Any]:
    """Собирает событие message_created в формате MAX."""
    return {
        "update_type": "message_created",
        "timestamp": 1_764_000_000_000,
        "chat_id": chat_id,
        "message": {
            "sender": {
                "user_id": user_id,
                "first_name": first_name,
                "username": username,
                "is_bot": False,
            },
            "recipient": {"chat_id": chat_id, "chat_type": chat_type},
            "timestamp": 1_764_000_000_000,
            "body": {"mid": mid, "seq": 1, "text": text},
        },
    }


def make_callback_update(
    payload: str,
    chat_id: int = 100,
    user_id: int = 1,
    first_name: str = "Иван",
    callback_id: str = "cb-1",
    mid: str = "mid-1",
) -> dict[str, Any]:
    """Собирает событие нажатия кнопки."""
    return {
        "update_type": "message_callback",
        "timestamp": 1_764_000_000_000,
        "chat_id": chat_id,
        "callback": {
            "callback_id": callback_id,
            "payload": payload,
            "user": {"user_id": user_id, "first_name": first_name, "is_bot": False},
            "timestamp": 1_764_000_000_000,
        },
        "message": {
            "sender": {"user_id": 999, "first_name": "MR Task Bot", "is_bot": True},
            "recipient": {"chat_id": chat_id, "chat_type": "chat"},
            "body": {"mid": mid, "seq": 1, "text": "Черновик"},
        },
    }
