# Внешние модули (плагины)

Любой каталог здесь с файлом `module.py` автоматически подхватывается при
запуске бота. Ядро править не нужно.

## Что уже лежит

| Модуль | Что делает | Включается |
|---|---|---|
| `vision_yandex` | читает картинки (скриншоты, фото) через Yandex Vision OCR и предлагает задачу | `YC_API_KEY` + `YC_FOLDER_ID` в `.env` |

Отключить встроенный плагин: `MODULES_DISABLED=vision_yandex`.

## Как добавить свою функцию

1. Скопируйте `app/modules/example` в `plugins/my_feature`.
2. Переименуйте манифест (`name="my_feature"`) и класс.
3. Перезапустите бота.

```
plugins/
└── my_feature/
    ├── __init__.py      # можно пустой
    └── module.py        # MODULE = MyFeatureModule
```

## Минимальный модуль

```python
from app.core.filters import Command
from app.core.keyboards import Keyboard, callback_button, payload
from app.core.plugins import Manifest, Module

MANIFEST = Manifest(
    name="my_feature",              # уникальное имя (идентификатор Python)
    title="Моя функция",
    version="1.0.0",
    description="Что делает модуль",
    commands=(("/mycmd", "Описание для меню бота"),),
)


class MyFeatureModule(Module):
    manifest = MANIFEST

    async def setup(self) -> None:
        @self.router.message(Command("mycmd"), priority=10)
        async def cmd_mycmd(ctx):
            kb = Keyboard().row(callback_button("Нажми", payload("my_feature", "action")))
            await ctx.reply("Привет!", kb)

        @self.router.callback(PayloadPrefix("my_feature:"), priority=10)
        async def on_button(ctx):
            await ctx.answer(notification="Работает")
            await ctx.reply("Кнопка нажата")


MODULE = MyFeatureModule
```

## Что доступно модулю

| Что | Как |
|---|---|
| Настройки | `self.settings` |
| База (репозитории) | `self.app.tasks`, `self.app.drafts`, `self.app.users`, `self.app.states`, `self.app.db` |
| LLM | `await self.app.llm.complete(system, user)` |
| Отправка | `await ctx.reply(...)`, `ctx.edit(...)`, `ctx.send_to_user(...)`, `ctx.send_file(...)` |
| Состояние диалога | `await ctx.set_state("my:step", **data)`, `ctx.state_name()` |
| Роль | `await ctx.is_admin()` |
| Фоновые задачи | переопределить `jobs()` и вернуть список `Job(...)` |
| Свои таблицы | добавить миграцию в `app/db/database.py` (список `MIGRATIONS`) |

## Фоновые задачи

```python
from app.core.scheduler import Job

def jobs(self):
    return [
        Job(name="my-feature-tick", func=self.tick, every=300),
        Job(name="my-feature-daily", func=self.daily, daily_at="10:00"),
    ]
```

`every` — не чаще, чем раз в 5 секунд. `daily_at` — время в часовом поясе бота
(`BOT_TIMEZONE`).

## Правила, чтобы не сломать бота

- Не отправляйте больше 2 сообщений в секунду в один чат — MAX ограничивает.
- Возвращайте `False` из обработчика сообщения, если он не обработал событие,
  иначе следующие обработчики не выполнятся.
- Не держите долгих операций в обработчике: MAX ждёт ответ 30 секунд.
- Имя модуля должно быть уникальным; при совпадении загрузится только один.
- Отключить модуль: `MODULES_DISABLED=my_feature` в `.env`.
