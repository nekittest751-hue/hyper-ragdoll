# BAZA TEST RANGE 1.0 — ЗИМНЕЕ ДОПОЛНЕНИЕ

Это зимнее дополнение к первому релизу BAZA TEST RANGE 1.0. Номер версии игры остаётся 1.0.

## Что обновлено

- Полностью переработано главное меню и игровые панели: разные секции, карточки, SVG-иконки, адаптация под телефон и ПК, верхний крестик для закрытия окон.
- Добавлена пауза по Esc, продолжение игры и возврат из главного меню в текущую сессию.
- Каталог событий разделён на «Природа», «Нападения / войны» и «Мощность». Добавлены «Ядерная боеголовка» как исключительно фантастическое, не реалистичное визуальное событие и «Магнитная буря».
- Для цунами построено высокое укрытие с металлической сеткой, платформой и лестницей. На платформу нужно подняться клавишей F рядом с лестницей; зелёный луч больше не используется как укрытие.
- «Танец чумы» длится 3:03, затрагивает только часть жителей, у каждого участника собственный BPM и фаза. Ритм-сканер появляется на время события. У части участников есть шанс 30% выбыть раньше; манекены возвращаются автоматически.
- Музыка «Танца чумы» встроена в репозиторий: `assets/plague-dance.wav`. Игрок не выбирает и не загружает собственные файлы.
- Сирена заменена на плавный двухтональный звук, генерируемый браузером.
- Транспорт получил инерционный разгон, накат, торможение и задний ход; в интерфейсе показывается скорость.
- Добавлены дополнительные манекены и детали транспорта.
- Добавлены пенный бластер, импульсный сканер и новые медицинские покупки.
- Разведывательный дрон покупается за 100 нокаутов и управляется из одной панели. За 250 нокаутов можно открыть улучшенный игровой разведывательный корпус «Шахед»; это только игровая модель без оружия или ударных функций.

## Деплой на Render

1. Распакуй архив и загрузи содержимое в GitHub-репозиторий.
2. В Render выбери **New → Blueprint** и подключи репозиторий.
3. Если создаёшь Web Service вручную: Build — `pip install -r requirements.txt`; Start — `uvicorn main:app --host 0.0.0.0 --port $PORT`.

Мультиплеер использует HTTP polling; WebSocket не требуется. Проект включает `main.py`, `render.yaml`, `requirements.txt`, `index.html` и папку `assets/`.

## Текущие ограничения

Blueprint настроен на бесплатный Web Service Render. На бесплатном инстансе SQLite-файл находится во временной файловой системе и может сбрасываться при перезапуске или новом деплое. Для постоянного хранения нужна поддерживаемая платформа хранения / Persistent Disk на подходящем тарифе.

Позиции игроков и состояние события комнаты синхронизируются сервером. Для «Танца чумы» сервер допускает длительность 183 секунды. NPC, физика, предметы, личные нокауты и инвентарь остаются локальными для каждого клиента. Для постоянного хранения серверной SQLite-БД на Render подключи Persistent Disk и задай `DATA_DIR=/var/data`.


## Winter Update hotfix — взаимодействия и лимит событий

- Контекстная кнопка взаимодействия появляется только рядом с доступным объектом. Для действия нужно удерживать кнопку; на ПК также работает удержание F.
- Лестница вышки переносит игрока на высоту глаз над сетчатым настилом. Вся внутренняя площадь платформы поддерживается как проходимая поверхность; с платформы можно спуститься обратно.
- Опасные сценарии (цунами, вымышленное событие с боеголовкой, магнитная буря) требуют удержания подтверждения 1,1 секунды.
- Лимит: 5 запусков любых событий за скользящие 5 часов. Дополнительные слоты покупаются за нокауты: +1 запуск за улучшение, максимум 5 улучшений. История запусков и улучшения сохраняются в localStorage браузера.
- Добавлено комедийное событие «Эпидемия ларперов»: костюмы, самодельный реквизит, распространение ролевой игры и новые реплики.

Лимит учитывается на стороне браузера и отдельно для каждого профиля устройства. Серверная проверка общего лимита между разными устройствами в этой сборке пока не реализована.


## Multiplayer final hotfix

- Client sends movement heartbeats without allowing overlapping POST requests; slow connections no longer create a queue of stale position updates.
- Polling is independent from movement updates and reports reconnect status without spamming every frame.
- Room state now returns the current host ID. Clients update host permissions automatically after ownership changes.
- If the host leaves or times out, the oldest active player becomes the new host.
- The leave endpoint removes the departing player and deletes an empty room; page exit sends a best-effort leave beacon.
- Stale players are cleaned up after 24 seconds, and room membership is capped at 16 active players.
- Event state remains host-authoritative; guests cannot overwrite the room event state with their local copy.
- Transport remains ordinary HTTP polling; no WebSocket dependency was added.

The multiplayer tests cover room creation/join, host-only event updates, peer snapshots, host migration, event stopping and room cleanup. This is a room-level multiplayer fix, not a full authoritative physics server: NPCs, vehicles, inventory, knockouts and player combat are still client-local.
