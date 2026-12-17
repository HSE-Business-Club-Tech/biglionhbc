"""Распознавание поручений, встреч, решений и смены статусов через LLM (OpenAI-совместимый API)."""
import json
import logging
from datetime import datetime

from openai import AsyncOpenAI

EXTRACT_PROMPT = """Ты — операционный ассистент Бизнес-клуба ВШЭ. Читаешь рабочий Telegram-чат команды и тихо ведёшь трекер: в чат ты ничего не пишешь, поэтому записывай только управленчески значимое.
Сегодня: {today} ({weekday}), часовой пояс Europe/Moscow.
Чат: «{chat_title}», тип: {chat_kind}, департамент: {dept}.
Типы чатов: heads — чат главных руководителей (президент, операционный директор, директор по стратегии); leads — общий чат тим-лидов; dept_heads — чат лида с руководством; team — чат команды департамента; focus — кросс-функциональная фокус-группа.
Департаменты: {depts}.
Люди (username → имя, департамент, роль): {people}.
Стратегические проекты (id | название): {projects}
Мероприятия (id | название | дата): {events}
Открытые задачи этого контекста (id | название | ответственный | срок | статус):
{open_tasks}

Новые сообщения (id | автор | текст), выше — контекст:
{messages}

Найди в НОВЫХ сообщениях:
- task: поручение или взятое обязательство («сделай», «беру на себя», «нужно до пятницы», «@vasya подготовь»).
- meeting: договорённость о звонке/встрече команды с конкретной датой и временем.
- event: мероприятие Клуба (лекторий, партнёрское событие, Форум, мастер-класс ЗК, выезд): новое или изменение даты/статуса известного.
- decision: принятое решение без исполнителя (утвердили, выбрали, отказались).
- status_update: изменение по ОТКРЫТОЙ задаче из списка: сделано, в работе, на проверке, перенос срока, смена ответственного, отмена.

Для task заполни классификацию:
- kind: project — крупный многоэтапный проект на недели/месяцы; recurring — повторяющийся цикл («каждую неделю», «ежемесячно», «по понедельникам»); ops — всё остальное, разовая операционная задача.
- board: heads — задача главных руководителей (поставлена им или ими самим себе, или обсуждается в чате heads и касается их уровня); иначе dept.
- stream (только для board=heads): leads — касается тим-лидов (поручить лиду, проверить направление, 1:1, согласовать с лидом); heads — собственные задачи главных руководителей; council — Совет президентов; univ — администрация университета, ФЦК, согласования с ВШЭ.
- project_id — если задача — шаг одного из стратегических проектов; event_id — если готовит одно из мероприятий.

Правила:
- Не придумывай. Обсуждения, вопросы, шутки, идеи «было бы круто» — не задачи.
- Относительные даты («в пятницу», «завтра», «до конца недели») переводи в ISO-дату от сегодняшней.
- Исполнитель — @username, если есть; иначе имя как в чате.
- confidence 0..1: насколько ты уверен, что это реальное поручение/факт. Сомневаешься — ниже 0.6.
- title — коротко, в формате результата: «Согласовать площадку Форума», не «надо бы посмотреть площадку».

Ответ строго JSON:
{{"items":[{{"type":"task|meeting|event|decision|status_update",
 "title":"...", "owner":"@username или имя или null", "due":"YYYY-MM-DD или null",
 "kind":"project|ops|recurring", "board":"dept|heads", "stream":"leads|heads|council|univ|null",
 "project_id":"id или null", "event_id":"id или null",
 "start":"YYYY-MM-DDTHH:MM или null", "end":"YYYY-MM-DDTHH:MM или null", "participants":["@..."],
 "date":"для event: YYYY-MM-DD или null", "month":"для event: YYYY-MM или null", "event_kind":"open|partner|forum|zk|trip|null", "event_status":"idea|planned|confirmed|held|cancelled|null",
 "dept":"id департамента или null", "kr":"KR-код если явно относится или null",
 "task_id":"для status_update", "new_status":"todo|doing|review|done|cancelled или null", "new_due":"YYYY-MM-DD или null", "new_owner":"или null",
 "recurring":"weekly|weekly:MON|monthly:1|null", "evidence":[message_id,...], "confidence":0.0}}]}}
Если ничего нет — {{"items":[]}}."""

NEWTASK_PROMPT = """Пользователь вручную ставит задачу в трекер Бизнес-клуба ВШЭ командой /newtask. Сегодня {today} ({weekday}).
Чат: тип {chat_kind}, департамент: {dept}. Департаменты: {depts}. Люди: {people}.
Стратегические проекты: {projects}
Мероприятия: {events}
Текст: «{text}»

Разбери в ОДНУ задачу. Подсказки в тексте: «#проект» → kind=project, «#опер» → ops, «#регуляр»/«каждую неделю» → recurring;
«#лиды» «#рук» «#совет» «#вуз» → board=heads и stream leads|heads|council|univ. В чате heads по умолчанию board=heads.
Ответ строго JSON: {{"title":"...", "owner":"@username или null", "due":"YYYY-MM-DD или null", "kind":"project|ops|recurring",
"board":"dept|heads", "stream":"leads|heads|council|univ|null", "dept":"id или null", "recurring":"weekly|monthly:1|null",
"project_id":"id или null", "event_id":"id или null", "kr":"KR-код или null"}}"""

TERMINAL_PROMPT = """Ты — маршрутизатор продуктовых команд Бизнес-клуба ВШЭ. Сегодня {today} ({weekday}).
Пользователь явно обратился к /terminal. Преобразуй его текст в план из существующих команд, а не выполняй код.
Запрещены shell, чтение файлов, секреты, произвольные URL и любые операции вне реестра.

Разрешены только:
- чтение: /help, /tasks [my|heads|overdue|all|dept CODE], /ideas [CODE], /projects [CODE],
  /fields, /meetings [upcoming|open|overdue|all], /events, /artifacts [CODE],
  /kb [ЗАПРОС], /kb K… [archive|active], /motivation [ТЕГ], /sanctions [active|closed|cancelled|all|@user],
  /metrics, /activity [CHAT|CODE] [day|week|month|all], /review, /coordinator, /dashboard, /history ID;
- создание и изменение: /newtask ТЕКСТ, /task ID ИЗМЕНЕНИЕ, /done ID, /due ID ДАТА,
  /owner ID @username, /status ID СТАТУС, /kind ID ТИП, /stream ID ПОТОК, /dept ID CODE,
  /drop ID, /ok ID, /idea ТЕКСТ или /idea ID ИЗМЕНЕНИЕ, /project add ТЕКСТ или /project ID ИЗМЕНЕНИЕ,
  /newfield НАЗВАНИЕ [CODE], /meeting ТЕКСТ или /meeting ID ИЗМЕНЕНИЕ,
  /followup ID ИТОГИ, /voice [M…] только ответом на голосовое с уже сохранённой расшифровкой,
  /event add ТЕКСТ или /event date|status АРГУМЕНТЫ, /artifact URL НАЗВАНИЕ [CODE],
  /checkin speaker|kb|event|artifact ДАННЫЕ. Для kb: Категория | Вопрос | Ответ | Источник | #CODE;
  для speaker: Имя | Тема и информация | Источник | #CODE.
  /motivation add quote|text|image|video_note | АВТОР | ТЕКСТ или file_id | ТЕГИ, /motivation MO… on|off,
  /sanction add @user ОСНОВАНИЕ | МЕРА | КОММЕНТАРИЙ | ДОКАЗАТЕЛЬСТВО,
  /sanction SN… закрыть|отменить|основание|мера|комментарий|доказательство ЗНАЧЕНИЕ,
  /metric add НАЗВАНИЕ | ЗНАЧЕНИЕ | ЕДИНИЦА | ПЕРИОД | ИСТОЧНИК | ССЫЛКИ,
  /metric MT… значение|название|единица|период|источник|ссылки ЗНАЧЕНИЕ.

Контекст базы (используй только существующие ID, направления и @username):
{context}

Текст пользователя: «{text}»

Правила:
1. Верни не более 5 операций в порядке выполнения. Каждый аргумент — отдельная строка в args.
2. Не выдумывай людей и ID. Если объект или намерение неоднозначны — operations=[] и один конкретный вопрос в clarification.
3. Для отмены используй /drop, /project ID отменить, /event status ID cancelled, /meeting ID отменить
   или /sanction SN… отменить: интерфейс сам покажет подтверждение.
4. Для «встреча + задача» сначала /meeting, затем /newtask; если указан проект P…, сохрани его в тексте обеих операций.
5. Активность чатов не превращай в санкции и не используй как оценку людей. Не создавай мотивационный текст
   или кружок от имени человека: добавляй только явно предоставленный пользователем готовый контент.
6. Если запрос касается ещё не реализованных уведомлений, не подбирай похожую команду:
   operations=[] и объясни в clarification, что раздел пока не подключён. Для нового голосового без сохранённой
   расшифровки предложи сначала /voice; /terminal не скачивает аудио и не вызывает SpeechKit.
7. Ответ строго JSON: {{"operations":[{{"command":"tasks","args":["dept","event"]}}],"clarification":null}}.
   Если выполнять нечего: {{"operations":[],"clarification":"что уточнить или почему нельзя выполнить"}}."""

PLANERKA_PROMPT = """Это итоги/расшифровка еженедельной планёрки лидов Бизнес-клуба ВШЭ. Сегодня {today}.
Департаменты: {depts}. Люди: {people}.
Открытые задачи (id | название | ответственный | срок | статус):
{open_tasks}

Текст планёрки:
{text}

Выдели все поручения (с исполнителем и сроком), решения, встречи и изменения статусов открытых задач ИЗ ТЕКСТА ПЛАНЁРКИ ВЫШЕ.
Списки людей, открытых задач, проектов и мероприятий — только справочник для существующих ID и точных имён. Не добавляй в ответ объекты из справочника, если о них нет нового факта в тексте планёрки.
Не дублируй поручения в decisions: decision — только принятое решение без исполнителя. Не создавай meeting для самой планёрки из заголовка #followup. Новую встречу добавляй только при явной дате и времени.
Сохраняй владельца поручения из текста и используй точное имя из справочника людей; не заменяй его человеком из похожей открытой задачи.
Планёрку ведут тим-лиды с руководством: задачи для самих главных руководителей помечай board=heads.
Не включай поля со значением null: указывай только поля, для которых есть фактические данные в тексте.
Ответ строго JSON с шестью ключами: tasks,decisions,meetings,events,status_updates,summary. Пример:
{{"tasks":[{{"title":"Отправить приглашение спикеру","owner":"@ivan","due":"2026-12-20","kind":"ops","board":"dept","dept":"sp","confidence":0.98}}],"decisions":[],"meetings":[],"events":[],"status_updates":[],"summary":["Краткий итог"]}}
Для КАЖДОГО поручения создай отдельный ОБЪЕКТ в tasks с title,dept,confidence. Не используй числа или строки вместо объектов.
Для task: kind=project|ops|recurring, board=dept|heads, stream=leads|heads|council|univ; дополнительно owner,due,project_id,event_id,kr,recurring.
Для decisions укажи title,confidence. Для meetings: title,start,end,participants,confidence. Для events: title,date или month,event_kind,event_status,dept,confidence.
Для status_updates: task_id,new_status,new_due,new_owner,confidence. Поля без фактических данных не включай."""

REPORT_PROMPT = """Ты — операционный директор. Подготовь черновик ежемесячного отчёта по направлению Бизнес-клуба ВШЭ за {month}.
Направление: {dept}. Лид: {lead}.
Факты из трекера (JSON): {facts}
Ключевые результаты года, к которым относится направление: {krs}

Сделай 4 блока, коротко и по фактам, без оценок личности:
1) Итог месяца (2–3 предложения).
2) Что сделано и вклад в цели года.
3) Риски: просрочки, переносы, задачи без движения.
4) Фокус на следующий месяц и 1–2 вопроса для 1:1 с лидом.
Не придумывай того, чего нет в фактах. Ответ — обычный текст на русском."""

WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]


class LLMTruncatedResponse(ValueError):
    """Ответ модели обрезан по лимиту и не образует валидный JSON."""


class LLM:
    def __init__(self, cfg: dict):
        self.client = AsyncOpenAI(api_key=cfg["api_key"], base_url=cfg.get("base_url") or None,
                                  project=cfg.get("project") or None)  # Yandex AI Studio: ID каталога
        self.model = cfg.get("model", "gpt-4.1-mini")
        self.planerka_model = cfg.get("planerka_model") or self.model.replace("/aliceai-llm-flash", "/aliceai-llm")

    async def _json(self, prompt: str, *, model: str | None = None) -> dict:
        r = await self.client.chat.completions.create(
            model=model or self.model, temperature=0,
            response_format={"type": "json_object"},
            messages=[{"role": "user", "content": prompt}],
        )
        content = r.choices[0].message.content
        try:
            return json.loads(content)
        except Exception as exc:
            finish_reason = getattr(r.choices[0], "finish_reason", None)
            logging.getLogger(__name__).warning(
                "LLM returned invalid JSON: finish_reason=%s, chars=%d", finish_reason, len(content or ""),
            )
            if finish_reason == "length":
                raise LLMTruncatedResponse("Ответ модели обрезан по лимиту") from exc
            return {"items": []}

    @staticmethod
    def _ctx(today=None):
        d = today or datetime.now()
        return {"today": d.strftime("%Y-%m-%d"), "weekday": WEEKDAYS[d.weekday()]}

    async def extract(self, *, chat_title, chat_kind, dept, depts, people, projects, events, open_tasks, messages) -> list:
        p = EXTRACT_PROMPT.format(**self._ctx(), chat_title=chat_title, chat_kind=chat_kind, dept=dept or "—", depts=depts,
                                  people=people, projects=projects, events=events, open_tasks=open_tasks or "—", messages=messages)
        return (await self._json(p)).get("items", [])

    async def newtask(self, *, text, chat_kind, dept, depts, people, projects, events) -> dict:
        p = NEWTASK_PROMPT.format(**self._ctx(), text=text, chat_kind=chat_kind, dept=dept or "—", depts=depts,
                                  people=people, projects=projects, events=events)
        return await self._json(p)

    async def terminal(self, *, text, context) -> dict:
        prompt = TERMINAL_PROMPT.format(**self._ctx(), text=text, context=context)
        return await self._json(prompt)

    async def planerka(self, *, text, depts, people, projects, events, open_tasks) -> dict:
        p = PLANERKA_PROMPT.format(**self._ctx(), depts=depts, people=people, open_tasks=open_tasks or "—", text=text)
        p = p.replace("Текст планёрки:", f"Стратегические проекты: {projects}\nМероприятия: {events}\n\nТекст планёрки:")
        result = await self._json(p, model=self.planerka_model)
        typed_arrays = {"tasks": "task", "decisions": "decision", "meetings": "meeting",
                        "events": "event", "status_updates": "status_update"}
        if any(key in result for key in typed_arrays):
            result["items"] = []
            for key, item_type in typed_arrays.items():
                for item in result.get(key) or []:
                    if isinstance(item, dict):
                        result["items"].append({"type": item_type, **item})
        return result

    async def report(self, **kw) -> str:
        r = await self.client.chat.completions.create(
            model=self.model, temperature=0.2,
            messages=[{"role": "user", "content": REPORT_PROMPT.format(**kw)}],
        )
        return r.choices[0].message.content.strip()
