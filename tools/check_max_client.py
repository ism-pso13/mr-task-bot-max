"""Проверка клиента MAX на локальном фейковом сервере (без токена)."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mock_max_server import MockMaxServer, make_message_update  # noqa: E402

from app.platforms.max.client import MaxClient  # noqa: E402
from app.platforms.max.transport import PollingTransport  # noqa: E402
from app.platforms.max.types import parse_update  # noqa: E402


async def main() -> None:
    server = MockMaxServer()
    base_url = await server.start()
    client = MaxClient(token="test-token", base_url=base_url, timeout=5)
    try:
        me = await client.me()
        print("me:", me["name"], "bot_id:", client.bot_id)

        sent = await client.send_message(
            text="**Тест**",
            chat_id=100,
            attachments=[{"type": "inline_keyboard", "payload": {"buttons": [[{"type": "callback", "text": "OK", "payload": "tasks:ok"}]]}}],
            format="markdown",
        )
        print("send:", sent["message"]["body"]["mid"], "| записано:", len(server.sent_messages))

        await client.edit_message("mid-1000", text="**Тест 2**")
        print("edit:", len(server.edited_messages))

        await client.answer_callback("cb-1", notification="Готово")
        print("answer:", server.answers[-1])

        admins = await client.get_admins(100)
        print("admins:", admins)

        uploaded = await client.upload_media("file", "test.txt", b"hello max")
        print("upload:", uploaded)

        await client.set_commands([{"name": "help", "description": "Справка"}])
        print("commands:", server.commands)

        # long polling: одно событие из очереди
        await server.push_update(make_message_update("@Иван завтра сдать отчёт"))
        received = []

        async def handler(update):
            received.append(update)

        transport = PollingTransport(client, handler, _Settings(), None)
        task = transport.start()
        await asyncio.sleep(0.7)
        await transport.stop()
        task.cancel()
        print("polling получил:", [(u.update_type, u.text) for u in received])

        parsed = parse_update(make_message_update("@Иван тест"))
        print("parse:", parsed.chat_id, parsed.user.display_name, "|", parsed.text)
    finally:
        await client.close()
        await server.stop()


class _Settings:
    poll_timeout = 1
    poll_limit = 100


if __name__ == "__main__":
    asyncio.run(main())
