# Большой Лев · Mini App

Первый срез Telegram Mini App: мобильный канбан задач с пятью статусами, перетаскиванием, фильтрами и поиском.

## Локальная разработка

```bash
npm ci
npm run dev -- --port 7100
```

Vite проксирует `/api/mini` на `http://127.0.0.1:8081`; адрес можно изменить через `MINIAPP_API_TARGET`.
Dev server подставляет тестовую подпись пользователя Telegram ID `42`: такой пользователь должен существовать
в справочнике `people` отдельной тестовой SQLite. Этот механизм не включается в production-сборку и не заменяет
реальную Telegram `initData`-аутентификацию.

## Проверка и сборка

```bash
npm run lint
npm run build
npm audit --omit=dev
```

Сборка записывается в `../dashboard/mini/`. Для Telegram требуется публичный HTTPS URL и настройка
`dashboard.miniapp_url`; API принимает только подписанные запросы известных участников Клуба.
