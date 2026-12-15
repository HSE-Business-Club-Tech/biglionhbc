// Сгенерировано tools/build_seed.py из bot/seed.json. В рабочем режиме файл перезаписывает бот.
window.CLUB_DATA = {
 "meta": {
  "updated_at": "2026-12-16T00:38:12+03:00",
  "mode": "seed",
  "source": "Стратегия Бизнес-клуба ВШЭ 2026–2027",
  "year": "2026–2027"
 },
 "streams": [
  {
   "id": "leads",
   "name": "Тим-лиды",
   "hint": "Поручения лидам, контроль направлений, 1:1, согласования"
  },
  {
   "id": "heads",
   "name": "Главные руководители",
   "hint": "Собственные задачи президента, операционного директора и директора по стратегии"
  },
  {
   "id": "council",
   "name": "Совет президентов",
   "hint": "Вопросы и решения для Совета президентов"
  },
  {
   "id": "univ",
   "name": "Администрация университета",
   "hint": "Согласования с ВШЭ, ФЦК, площадки, документы"
  }
 ],
 "kinds": [
  {
   "id": "project",
   "name": "Стратегические проекты"
  },
  {
   "id": "ops",
   "name": "Операционные задачи"
  },
  {
   "id": "recurring",
   "name": "Регулярные циклы"
  }
 ],
 "events": [
  {
   "id": "E01",
   "title": "Конференция Forbes «Успех до 30: как они это сделали?»",
   "date": "2026-09-15",
   "month": "2026-09",
   "kind": "partner",
   "dept": "event",
   "status": "held",
   "place": null,
   "note": "План: 1 500–2 000 гостей и 50 спикеров. Итоги не внесены",
   "src": 10
  },
  {
   "id": "E02",
   "title": "Партнёрский ивент с Точка Банком",
   "date": null,
   "month": "2026-12",
   "kind": "partner",
   "dept": "event",
   "status": "planned",
   "place": null,
   "note": "Дата не указана в стратегии",
   "src": 10
  },
  {
   "id": "E03",
   "title": "Форум 2027",
   "date": null,
   "month": "2027-05",
   "kind": "forum",
   "dept": "event",
   "status": "planned",
   "place": null,
   "note": "Ориентир 5 000 участников, анонс эндаумента. Месяц по контрольным точкам, точная дата не задана",
   "src": 11
  },
  {
   "id": "E04",
   "title": "Международная поездка",
   "date": null,
   "month": null,
   "kind": "trip",
   "dept": "lead",
   "status": "idea",
   "place": "Центральная Азия / Азербайджан или Ближний Восток",
   "note": "Дата определяется отдельно",
   "src": 16
  },
  {
   "id": "E05",
   "title": "Мастер-классы и выезд Закрытого Клуба (≥3 + 1)",
   "date": null,
   "month": null,
   "kind": "zk",
   "dept": "zk",
   "status": "idea",
   "place": null,
   "note": "Даты не заданы",
   "src": 15
  }
 ],
 "open_events_target": {
  "count": 8,
  "note": "Состав 8 открытых мероприятий ещё не закреплён (срок по стратегии 30 ноября)",
  "src": 22
 },
 "event_templates": {
  "open": [
   {
    "offset": -28,
    "title": "Спикер подтверждён",
    "dept": "sp"
   },
   {
    "offset": -21,
    "title": "Площадка и дата согласованы",
    "dept": "event"
   },
   {
    "offset": -21,
    "title": "Анонс и регистрация",
    "dept": "mkt"
   },
   {
    "offset": -14,
    "title": "Макеты и визуал",
    "dept": "brand"
   },
   {
    "offset": -7,
    "title": "Съёмка и техника",
    "dept": "prod"
   },
   {
    "offset": -3,
    "title": "Списки гостей и пропуска",
    "dept": "admin"
   },
   {
    "offset": -1,
    "title": "Финальный тайминг и роли",
    "dept": "event"
   },
   {
    "offset": 3,
    "title": "Итоги: фото, пост, цифры",
    "dept": "mkt"
   }
  ],
  "partner": [
   {
    "offset": -35,
    "title": "Условия с партнёром согласованы",
    "dept": "sp"
   },
   {
    "offset": -28,
    "title": "Спикер подтверждён",
    "dept": "sp"
   },
   {
    "offset": -21,
    "title": "Площадка и дата согласованы",
    "dept": "event"
   },
   {
    "offset": -21,
    "title": "Анонс и регистрация",
    "dept": "mkt"
   },
   {
    "offset": -14,
    "title": "Макеты и визуал",
    "dept": "brand"
   },
   {
    "offset": -7,
    "title": "Съёмка и техника",
    "dept": "prod"
   },
   {
    "offset": -3,
    "title": "Списки гостей и пропуска",
    "dept": "admin"
   },
   {
    "offset": -1,
    "title": "Финальный тайминг и роли",
    "dept": "event"
   },
   {
    "offset": 3,
    "title": "Итоги: фото, пост, цифры",
    "dept": "mkt"
   },
   {
    "offset": 7,
    "title": "Отчёт партнёру",
    "dept": "sp"
   }
  ],
  "forum": [
   {
    "offset": -120,
    "title": "Площадка утверждена",
    "dept": "event"
   },
   {
    "offset": -100,
    "title": "Бюджет Форума",
    "dept": "admin"
   },
   {
    "offset": -90,
    "title": "Программа и ключевые спикеры",
    "dept": "sp"
   },
   {
    "offset": -75,
    "title": "Партнёрский пакет разослан",
    "dept": "sp"
   },
   {
    "offset": -60,
    "title": "Старт регистрации и продвижения",
    "dept": "mkt"
   },
   {
    "offset": -60,
    "title": "Приложение Форума: первая версия",
    "dept": "it"
   },
   {
    "offset": -45,
    "title": "Айдентика Форума",
    "dept": "brand"
   },
   {
    "offset": -30,
    "title": "Набор и обучение волонтёров",
    "dept": "hr"
   },
   {
    "offset": -14,
    "title": "Сцена, свет, трансляция",
    "dept": "prod"
   },
   {
    "offset": -7,
    "title": "Генеральный тайминг",
    "dept": "event"
   },
   {
    "offset": -1,
    "title": "Прогон",
    "dept": "event"
   },
   {
    "offset": 7,
    "title": "Итоги и отчёты партнёрам",
    "dept": "sp"
   }
  ],
  "zk": [
   {
    "offset": -21,
    "title": "Тема и эксперт",
    "dept": "zk"
   },
   {
    "offset": -14,
    "title": "Анонс резидентам",
    "dept": "zk"
   },
   {
    "offset": -3,
    "title": "Площадка и список",
    "dept": "admin"
   },
   {
    "offset": 3,
    "title": "Обратная связь резидентов",
    "dept": "zk"
   }
  ],
  "trip": [
   {
    "offset": -90,
    "title": "Направление и бюджет",
    "dept": "lead"
   },
   {
    "offset": -60,
    "title": "Программа визитов",
    "dept": "sp"
   },
   {
    "offset": -45,
    "title": "Состав участников",
    "dept": "zk"
   },
   {
    "offset": -30,
    "title": "Билеты и документы",
    "dept": "admin"
   },
   {
    "offset": 7,
    "title": "Итоги поездки",
    "dept": "mkt"
   }
  ]
 },
 "event_reminders": [
  30,
  14,
  7,
  3,
  1
 ],
 "artifacts": [],
 "departments": [
  {
   "id": "lead",
   "name": "Руководство",
   "lead": "Дима Пальчиков",
   "note": "Президент, координатор и советник Клуба"
  },
  {
   "id": "event",
   "name": "Event",
   "lead": "Вика Гливина"
  },
  {
   "id": "sp",
   "name": "Speakers & Partners",
   "lead": "Кристина Прокудина"
  },
  {
   "id": "mkt",
   "name": "Marketing",
   "lead": "Аня Ли"
  },
  {
   "id": "brand",
   "name": "Branding",
   "lead": "Федя Кузнецов"
  },
  {
   "id": "prod",
   "name": "Production",
   "lead": "Настя Кочеткова"
  },
  {
   "id": "it",
   "name": "IT",
   "lead": "Инсаф Мингазов"
  },
  {
   "id": "admin",
   "name": "Administration",
   "lead": "Вероника Надточей"
  },
  {
   "id": "hr",
   "name": "HR",
   "lead": "Соня-Милана Заева"
  },
  {
   "id": "zk",
   "name": "Закрытый Клуб",
   "lead": "Соня Конотоп"
  }
 ],
 "directions": [
  {
   "code": "admin",
   "name": "Administration",
   "description": null,
   "state": "active",
   "created_at": "2026-12-16T00:38:12+03:00",
   "updated_at": "2026-12-16T00:38:12+03:00",
   "version": 1
  },
  {
   "code": "brand",
   "name": "Branding",
   "description": null,
   "state": "active",
   "created_at": "2026-12-16T00:38:12+03:00",
   "updated_at": "2026-12-16T00:38:12+03:00",
   "version": 1
  },
  {
   "code": "event",
   "name": "Event",
   "description": null,
   "state": "active",
   "created_at": "2026-12-16T00:38:12+03:00",
   "updated_at": "2026-12-16T00:38:12+03:00",
   "version": 1
  },
  {
   "code": "hr",
   "name": "HR",
   "description": null,
   "state": "active",
   "created_at": "2026-12-16T00:38:12+03:00",
   "updated_at": "2026-12-16T00:38:12+03:00",
   "version": 1
  },
  {
   "code": "it",
   "name": "IT",
   "description": null,
   "state": "active",
   "created_at": "2026-12-16T00:38:12+03:00",
   "updated_at": "2026-12-16T00:38:12+03:00",
   "version": 1
  },
  {
   "code": "lead",
   "name": "Руководство",
   "description": null,
   "state": "active",
   "created_at": "2026-12-16T00:38:12+03:00",
   "updated_at": "2026-12-16T00:38:12+03:00",
   "version": 1
  },
  {
   "code": "mkt",
   "name": "Marketing",
   "description": null,
   "state": "active",
   "created_at": "2026-12-16T00:38:12+03:00",
   "updated_at": "2026-12-16T00:38:12+03:00",
   "version": 1
  },
  {
   "code": "prod",
   "name": "Production",
   "description": null,
   "state": "active",
   "created_at": "2026-12-16T00:38:12+03:00",
   "updated_at": "2026-12-16T00:38:12+03:00",
   "version": 1
  },
  {
   "code": "sp",
   "name": "Speakers & Partners",
   "description": null,
   "state": "active",
   "created_at": "2026-12-16T00:38:12+03:00",
   "updated_at": "2026-12-16T00:38:12+03:00",
   "version": 1
  },
  {
   "code": "zk",
   "name": "Закрытый Клуб",
   "description": null,
   "state": "active",
   "created_at": "2026-12-16T00:38:12+03:00",
   "updated_at": "2026-12-16T00:38:12+03:00",
   "version": 1
  }
 ],
 "ideas": [],
 "knowledge": [],
 "motivations": [],
 "sanctions": [],
 "metrics": [],
 "activity": [],
 "projects": [],
 "objectives": [
  {
   "id": "O1",
   "title": "Преемственность",
   "krs": [
    {
     "id": "KR1.1",
     "title": "Следующий президент выбран, передача управления подготовлена",
     "target": "Да",
     "current": null,
     "unit": "",
     "due": "2027-06-30",
     "dept": "lead",
     "src": 18
    },
    {
     "id": "KR1.2",
     "title": "Пилот индивидуальных планов развития",
     "target": "8–12 участников",
     "current": null,
     "unit": "",
     "due": "2027-06-30",
     "dept": "hr",
     "src": 9
    },
    {
     "id": "KR1.3",
     "title": "Передача знаний в каждом департаменте: роли, заместители, инструкции, доступы",
     "target": "все 10 департаментов",
     "current": null,
     "unit": "",
     "due": "2027-06-30",
     "dept": "admin",
     "src": 9
    }
   ]
  },
  {
   "id": "O2",
   "title": "Партнёры и узнаваемость",
   "krs": [
    {
     "id": "KR2.1",
     "title": "Открытые мероприятия в годовом календаре",
     "target": 8,
     "current": null,
     "unit": "мер.",
     "due": "2027-06-30",
     "dept": "event",
     "src": 18
    },
    {
     "id": "KR2.2",
     "title": "Партнёрские офлайн-события",
     "target": 4,
     "current": null,
     "unit": "соб.",
     "due": "2027-06-30",
     "dept": "event",
     "src": 10
    },
    {
     "id": "KR2.3",
     "title": "Участники Форума 2027",
     "target": 5000,
     "current": null,
     "unit": "чел.",
     "due": "2027-05-31",
     "dept": "event",
     "src": 11
    },
    {
     "id": "KR2.4",
     "title": "Подписчики Telegram",
     "target": 18000,
     "baseline": 15000,
     "current": 15000,
     "current_note": "стартовая база по стратегии",
     "unit": "подп.",
     "due": "2027-06-30",
     "dept": "mkt",
     "src": 22
    }
   ]
  },
  {
   "id": "O3",
   "title": "Совет Клуба и выпускники",
   "krs": [
    {
     "id": "KR3.1",
     "title": "Совет Клуба сформирован, регулярное взаимодействие",
     "target": "Да",
     "current": null,
     "unit": "",
     "due": "2027-06-30",
     "dept": "lead",
     "src": 18
    },
    {
     "id": "KR3.2",
     "title": "Сбор в эндаумент к маю",
     "target": 3000000,
     "current": null,
     "unit": "₽",
     "due": "2027-05-31",
     "dept": "lead",
     "src": 14
    },
    {
     "id": "KR3.3",
     "title": "Доля активных резидентов ЗК",
     "target": 60,
     "baseline": 47,
     "current": 47,
     "current_note": "ориентир по стратегии",
     "unit": "%",
     "due": "2027-06-30",
     "dept": "zk",
     "src": 15
    }
   ]
  }
 ],
 "milestones": [
  {
   "period": "Сентябрь–ноябрь",
   "end": "2026-11-30",
   "title": "15 сентября: Forbes. Лиды, календарь, бренд-платформа"
  },
  {
   "period": "Декабрь–январь",
   "end": "2027-01-31",
   "title": "Ивент с Точкой, ревью полугодия, сбор в эндаумент"
  },
  {
   "period": "Февраль–апрель",
   "end": "2027-04-30",
   "title": "Подготовка Форума, сбор средств, работа с выпускниками"
  },
  {
   "period": "Май",
   "end": "2027-05-31",
   "title": "Цель 3 млн рублей и анонс эндаумента на Форуме"
  },
  {
   "period": "Май–июнь",
   "end": "2027-06-30",
   "title": "Итоги года, передача знаний и следующий состав"
  }
 ],
 "tasks": [
  {
   "id": "T02",
   "title": "Согласовать состав, роль и формат Совета Клуба",
   "dept": "lead",
   "owner": null,
   "status": "backlog",
   "due": null,
   "kr": "KR3.1",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "heads",
   "stream": "heads",
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T05",
   "title": "Выбрать направление международной поездки",
   "dept": "lead",
   "owner": null,
   "status": "backlog",
   "due": null,
   "kr": null,
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "heads",
   "stream": "heads",
   "event_id": "E04",
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T06",
   "title": "Проработать размещение партнёрских средств Форума",
   "dept": "lead",
   "owner": null,
   "status": "backlog",
   "due": null,
   "kr": "KR3.2",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "heads",
   "stream": "heads",
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T31",
   "title": "Статьи резидентов и истории выпускников",
   "dept": "mkt",
   "owner": null,
   "status": "backlog",
   "due": null,
   "kr": "KR2.4",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T50",
   "title": "Второй сезон подкаста",
   "dept": "prod",
   "owner": null,
   "status": "backlog",
   "due": null,
   "kr": "KR2.4",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T61",
   "title": "Продление облака, безопасность, аналитика",
   "dept": "it",
   "owner": null,
   "status": "backlog",
   "due": null,
   "kr": null,
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T71",
   "title": "Бюджет Форума на 5 000 участников",
   "dept": "admin",
   "owner": null,
   "status": "backlog",
   "due": null,
   "kr": "KR2.3",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": "E03",
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T90",
   "title": "База компетенций резидентов и работа с запросами",
   "dept": "zk",
   "owner": null,
   "status": "backlog",
   "due": null,
   "kr": "KR3.3",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "R01",
   "title": "Планёрка лидов: итоги и поручения",
   "dept": "lead",
   "owner": null,
   "status": "todo",
   "due": null,
   "kr": null,
   "source": "rhythm",
   "recurring": "weekly",
   "kind": "recurring",
   "board": "heads",
   "stream": "leads",
   "event_id": null,
   "project_id": null,
   "note": "День планёрки не указан, задать: /due R01 ГГГГ-ММ-ДД",
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "R03",
   "title": "Сводка к планёрке: просрочки и сроки недели",
   "dept": "lead",
   "owner": "бот",
   "status": "todo",
   "due": null,
   "kr": null,
   "source": "rhythm",
   "recurring": "weekly",
   "kind": "recurring",
   "board": "heads",
   "stream": "leads",
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": true,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T10",
   "title": "Конференция Forbes «Успех до 30»: итоги",
   "dept": "event",
   "owner": null,
   "status": "review",
   "due": "2026-09-15",
   "kr": "KR2.2",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": "E01",
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T12",
   "title": "Закрепить состав 8 открытых мероприятий",
   "dept": "event",
   "owner": null,
   "status": "backlog",
   "due": "2026-11-30",
   "kr": "KR2.1",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T40",
   "title": "Бренд-платформа и единый брендбук",
   "dept": "brand",
   "owner": null,
   "status": "backlog",
   "due": "2026-11-30",
   "kr": null,
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T11",
   "title": "Декабрьский ивент с Точка Банком",
   "dept": "event",
   "owner": null,
   "status": "backlog",
   "due": "2026-12-31",
   "kr": "KR2.2",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": "E02",
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "R02",
   "title": "Ежемесячный разбор работы лидов и направлений",
   "dept": "lead",
   "owner": null,
   "status": "todo",
   "due": "2027-01-01",
   "kr": null,
   "source": "rhythm",
   "recurring": "monthly:1",
   "kind": "recurring",
   "board": "heads",
   "stream": "leads",
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": true,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T04",
   "title": "Ревью полугодия",
   "dept": "lead",
   "owner": null,
   "status": "backlog",
   "due": "2027-01-31",
   "kr": null,
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "heads",
   "stream": "leads",
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T13",
   "title": "Форум 2027: площадка и логистика на 5 000",
   "dept": "event",
   "owner": null,
   "status": "backlog",
   "due": "2027-04-30",
   "kr": "KR2.3",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": "E03",
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T20",
   "title": "Спикеры и партнёры Форума 2027",
   "dept": "sp",
   "owner": null,
   "status": "backlog",
   "due": "2027-04-30",
   "kr": "KR2.3",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": "E03",
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T60",
   "title": "Приложение для внешней аудитории: выпуск",
   "dept": "it",
   "owner": null,
   "status": "backlog",
   "due": "2027-04-30",
   "kr": null,
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T03",
   "title": "Эндаумент: предложение донорам и учёт взносов",
   "dept": "lead",
   "owner": null,
   "status": "backlog",
   "due": "2027-05-31",
   "kr": "KR3.2",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "heads",
   "stream": "univ",
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T32",
   "title": "Продвижение Форума 2027",
   "dept": "mkt",
   "owner": null,
   "status": "backlog",
   "due": "2027-05-31",
   "kr": "KR2.3",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": "E03",
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T41",
   "title": "Пилот Branding для приложения",
   "dept": "brand",
   "owner": null,
   "status": "backlog",
   "due": "2027-05-31",
   "kr": null,
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T51",
   "title": "Производство Форума 2027",
   "dept": "prod",
   "owner": null,
   "status": "backlog",
   "due": "2027-05-31",
   "kr": "KR2.3",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": "E03",
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T62",
   "title": "Приложение Форума 2027",
   "dept": "it",
   "owner": null,
   "status": "backlog",
   "due": "2027-05-31",
   "kr": "KR2.3",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": "E03",
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T01",
   "title": "Поиск и подготовка следующего президента",
   "dept": "lead",
   "owner": null,
   "status": "backlog",
   "due": "2027-06-30",
   "kr": "KR1.1",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "heads",
   "stream": "heads",
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T30",
   "title": "Рост Telegram с 15 до 18 тыс.",
   "dept": "mkt",
   "owner": null,
   "status": "backlog",
   "due": "2027-06-30",
   "kr": "KR2.4",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T70",
   "title": "Передача знаний: роли, заместители, доступы, архив",
   "dept": "admin",
   "owner": null,
   "status": "backlog",
   "due": "2027-06-30",
   "kr": "KR1.3",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T80",
   "title": "Пилот ИПР на 8–12 участниках",
   "dept": "hr",
   "owner": null,
   "status": "backlog",
   "due": "2027-06-30",
   "kr": "KR1.2",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T81",
   "title": "Следующий состав команды",
   "dept": "hr",
   "owner": null,
   "status": "backlog",
   "due": "2027-06-30",
   "kr": "KR1.1",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T91",
   "title": "≥3 мастер-класса и 1 выезд с командой",
   "dept": "zk",
   "owner": null,
   "status": "backlog",
   "due": "2027-06-30",
   "kr": "KR3.3",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": "E05",
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  },
  {
   "id": "T92",
   "title": "Оценка вовлечённости и обновление состава до 65–70",
   "dept": "zk",
   "owner": null,
   "status": "backlog",
   "due": "2027-06-30",
   "kr": "KR3.3",
   "source": "strategy",
   "recurring": null,
   "kind": "project",
   "board": "dept",
   "stream": null,
   "event_id": null,
   "project_id": null,
   "note": null,
   "confirmed": false,
   "needs_review": false,
   "chat": null,
   "done_at": null,
   "version": 1,
   "updated_at": null
  }
 ],
 "meetings": [],
 "calendar_events": [],
 "followups": [],
 "decisions": [],
 "lead_reports": [],
 "first_report": "2027-01-01"
};
