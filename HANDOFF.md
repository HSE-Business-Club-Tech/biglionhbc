# HANDOFF — передача проекта между ИИ-ассистентами

Этот файл — «память проекта». Начиная новый этап в любом ИИ (другой аккаунт, ChatGPT, Claude, Cursor и т. п.),
дайте ему этот файл + README.md и попросите: «Прочитай HANDOFF.md, продолжи со следующего шага, в конце обнови HANDOFF.md».

## Что это
Проект «Большой Лев» (репозиторий HSE-Business-Club-Tech/biglionhbc).
Один Telegram-бот на все чаты Бизнес-клуба ВШЭ: задачи из фоллоу-апов встреч и команды /newtask,
встречи в календарь (Яндекс, CalDAV), мероприятия с подготовительными задачами, артефакты департаментов,
напоминания и ежемесячная аналитика — только в чат главных руководителей. Дашборд/канбан — dashboard/index.html + data.js.
2026-12-03 проект перенесён из Perplexity в Kimi Work, развитие продолжается там и в этом репозитории.

## Структура
- bot/main.py — команды и логика (python-telegram-bot), bot/db.py — SQLite, bot/llm.py — промпты и вызов модели
  (OpenAI-совместимый API), bot/gcal.py — Google Calendar, bot/export.py — выгрузка data.js для дашборда,
  bot/metrics.py — метрики отчётов, bot/seed.json — стартовые задачи/мероприятия/шаблоны.
- dashboard/ — статичная страница (вкладки #overview #board #heads #events #depts #rhythm), читает data.js.
- config.example.yaml — образец настроек; реальный config.yaml и ключи в git НЕ кладём.
- package.json + serve.mjs — локальный предпросмотр дашборда без бота: `npm run dev -- --port 7100`
  (раздаёт dashboard/, данных хватает из data.js; обновить стартовые данные — `python tools/build_seed.py`).

## Принятые решения
- Один бот на все чаты; напоминания и аналитика только в чат руководителей (notify.heads_only).
- Типы задач: проекты / операционные / регулярные. Канбан руководителей: стримы лиды / руководители / совет президентов / администрация вуза.
- Модель: Yandex AI Studio (base_url https://ai.api.cloud.yandex.net/v1, project = folder_id, model gpt://<folder_id>/aliceai-llm-flash).
  Данные остаются в РФ; OpenAI не работает с российских IP.
- Сервер: VPS на Ubuntu + Docker (Timeweb Cloud или Yandex Cloud VM).
- Приглашения на встречи (2026-12-03): у бота есть справочник людей с email. Встреча из чата создаётся
  с конкретными участниками (уже извлекаются LLM как @username), приглашение уходит ТОЛЬКО им —
  письмом с .ics (METHOD:REQUEST) через SMTP клубной почты; принявшие видят событие в своём
  Google/Apple/Яндекс-календаре. Никакой массовой рассылки всем. Сервисный аккаунт Google без
  Workspace приглашать участников не может, поэтому приглашения — через почту, а не Calendar API.
  Опция на будущее: Yandex Calendar через CalDAV вместо Google (события в Яндексе; участникам — те же .ics-письма).
- Стек календаря и почты (2026-12-08): Google отклонён — Google Cloud требует 2FA на клубном аккаунте,
  включить её нет возможности; Gmail SMTP без 2FA тоже недоступен. Решено: **Яндекс Календарь через CalDAV**
  (переписать bot/gcal.py, библиотека caldav, https://caldav.yandex.ru, пароль приложения) и
  **клубная почта hsebusinessclubglobal@hsebusinessclub.ru** для .ics-приглашений (smtp.yandex.ru:465 SSL, пароль приложения).
  Созданный Google Календарь не используется; его ID в локальном config.yaml можно игнорировать.

## Состояние (обновлять в конце каждого этапа)
- [x] Код бота и дашборд написаны, смоук-тест пройден.
- [x] Поддержка Yandex AI Studio (поле llm.project).
- [x] Дашборд развёрнут локально в Kimi Work (2026-12-03): `npm run dev`, стартовые данные собраны build_seed.py.
- [x] Код залит в GitHub: https://github.com/HSE-Business-Club-Tech/biglionhbc, ветка main (2026-12-03).
      Репозиторий публичный по решению владельца; развитие проекта — только здесь.
      Внимание: у организации включены OAuth App restrictions, GitHub MCP писать не может — пушить через локальный git.
- [ ] Режим `mode: followups | full` и команда /followup (обсуждается: старт с фоллоу-апов + /newtask, полный мониторинг — опция).
- [ ] Расшифровка голосовых через Yandex SpeechKit (сейчас stt_model рассчитан на OpenAI whisper).
- [x] Ключи Telegram (2026-12-03): BotFather-токен и user_id админа внесены в локальный config.yaml
      через страницу /setup (serve.mjs + setup.html). Бот @biglionhbc_agent, Privacy Mode отключён.
- [x] Доступы клубного Яндекс-аккаунта (2026-12-08): IMAP включён и настройки сохранены, пароли приложений
      biglion-smtp-v2 и biglion-caldav созданы; SMTP и CalDAV внесены в локальный config.yaml (в git не попадают).
      Логин для SMTP/CalDAV: hsebusinessclubglobal@hsebusinessclub.ru; From для писем: hsebusinessclubglobal@hsebusinessclub.ru.
      SMTP-авторизация и CalDAV PROPFIND проверены успешно (HTTP 207), письма при проверке не отправлялись.
      Создан календарь «Бизнес-клуб ВШЭ · Большой Лев», его название указано в caldav.calendar.
      2026-12-09 создано тестовое событие на 10.12.2026 19:00–19:30 мск с участником dl1.karpenko@gmail.com;
      пользователь подтвердил получение приглашения. Тестовое событие пока не удалено.
- [x] Блок 3 на странице /setup обновлён: Google Calendar ID убран, отображаются Яндекс Календарь
      и единый аккаунт hsebusinessclubglobal@hsebusinessclub.ru; пароли на страницу не выводятся.
- [x] Yandex AI Studio настроен (2026-12-09): облако cloud-gihpee, каталог default,
      folder_id b1gipo55rmnek2tg54d5. Создан отдельный сервисный аккаунт biglionhbc-agent
      (ajehqg14amao1s7dk8c6) только с ролью ai.languageModels.user; API-ключ biglionhbc-local
      ограничен областью yc.ai.languageModels.execute и сохранён в локальном config.yaml.
      Модель gpt://b1gipo55rmnek2tg54d5/aliceai-llm-flash. Прямой вызов и вызов с параметрами
      OpenAI-совместимого клиента бота (Bearer + OpenAI-Project + JSON response_format) прошли с HTTP 200.
      Существующий ai-studio-536e39 не изменялся.
- [x] Локальное окружение и безопасный смоук-тест (2026-12-09): Python 3.12, зависимости
      requirements.txt установлены в .venv (исключено из git). main() собрал 28 обработчиков
      и 5 плановых заданий; Telegram getMe подтвердил @biglionhbc_agent. LLM.newtask через
      код бота корректно разобрал тестовую задачу с исполнителем и сроком. Polling специально
      не запускался: переписка не читалась, сообщения не отправлялись, тестовая задача не сохранялась.
      Предупреждение об отключённом Google Calendar ожидаемо до перевода bot/gcal.py на CalDAV.
- [ ] Список лидов.
- [ ] Перевести bot/gcal.py на Яндекс CalDAV (caldav.yandex.ru): создание встреч, чтение ближайших,
      выбор календаря по caldav.calendar; добавить настройки SMTP/CalDAV на страницу /setup.
- [ ] Справочник людей: поле email в people (миграция), команда /email @user addr для админов/руководства.
- [ ] Приглашения участникам встреч по email: SMTP **hsebusinessclubglobal@hsebusinessclub.ru**
      (выбрано 2026-12-08; smtp.yandex.ru:465 SSL, логин = полный адрес, пароль приложения Яндекса),
      .ics METHOD:REQUEST, только участникам; настройки в config.yaml (smtp host/user/password/from).
- [ ] Аренда VPS, сборка и запуск контейнера по README (есть Dockerfile), /bind во всех чатах.
- [ ] Хостинг дашборда вне Perplexity: отдавать dashboard/ с самого сервера под паролем (рекомендуется) или через закрытый хостинг.
- [ ] Уточнить у клуба: статусы просроченных задач, даты мероприятий, шаблоны подготовки, распределение по стримам.

## Правила для ИИ
- Никогда не просить ключи в чате: пользователь вписывает их в config.yaml на сервере сам.
- Перед правками прочитать нужный файл целиком; после этапа — обновить раздел «Состояние».
