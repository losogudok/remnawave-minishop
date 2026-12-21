# Регистрация участия в розыгрыше по кнопке из email-рассылки

## Текущее состояние

Кнопка `giveaway_join` уже доступна в редакторе рассылок (`frontend/src/admin/sections/BroadcastSection.svelte`), но в каналах работает по-разному (`backend/bot/services/message_composition.py`):

- **Telegram**: отправляется inline-кнопка с `callback_data="giveaway:join"`. При нажатии бот вызывает `giveaway_join_callback` (`backend/bot/handlers/user/giveaway.py`) и сразу записывает участие в БД.
- **Email**: в письмо подставляется общий `fallback_url` — ссылка на главную Mini App (`?startapp=home`) или на бота. При клике из письма пользователь не регистрируется автоматически: ему нужно открыть Mini App, авторизоваться (если нет сессии) и повторно нажать «Участвовать» в `frontend/src/webapp/HomeGiveawayCard.svelte`.

> Без доработок кода рассылку с кнопкой `giveaway_join` по почте можно запускать уже сейчас, но это сценарий в 2 шага (переход из письма в Mini App → клик по карточке розыгрыша).

## Целевая архитектура

В проекте уже есть готовый паттерн для подписанных ссылок в письмах без авторизации — страница управления уведомлениями `/unsubscribe?token=...`:

- `backend/bot/services/user_notification_preferences.py` — выпуск и проверка HMAC-SHA256 токенов;
- `backend/bot/app/web/webapp/notification_preferences.py` — `GET` (чтение состояния) + `POST` (мутация);
- `frontend/src/webapp/NotificationUnsubscribeApp.svelte` — standalone-страница без cookie-сессии.

Для email-кнопки «Участвовать» рекомендуется повторить ту же схему.

### 1. Подписанный per-recipient токен (`backend/bot/services/giveaway_service.py`)

Добавить функции генерации, проверки и построения URL (по аналогии с `create_email_preferences_token` / `verify_email_preferences_token` / `build_email_preferences_url`):

- **Подпись**: HMAC-SHA256 на `settings.WEBAPP_SESSION_SECRET` с отдельным domain separator, например `b"remnawave-minishop:giveaway-join:v1\0"`.
- **Payload**:
  - `user_id` — ID пользователя;
  - `email_digest` — SHA-256 от нормализованного email получателя;
  - `slug` — текущий `giveaway_slug(settings)` (ссылка из старого розыгрыша не сможет зарегистрировать в новом);
  - `version` — версия формата токена (`1`).
- **Целевой URL**: `<SUBSCRIPTION_MINI_APP_URL>/giveaway/join?token=<token>`.

### 2. Персонализация кнопки `giveaway_join` для email-рассылок

Сейчас кнопки кешируются только по языку (если в URL нет шорткодов), а `email_links_for_buttons` берёт статичный `button.url`.

- В `EmailBroadcastChannelProvider.dispatch` (`backend/bot/services/broadcast_channels_builtin.py`) и в legacy-ветке `backend/bot/app/web/admin_api_impl/broadcast.py` для кнопок с `kind == BUTTON_KIND_GIVEAWAY_JOIN` подменять `url` на персональную подписанную ссылку конкретного получателя `(user_id, email)`.
- Для Telegram ничего не меняется — там сохраняется общий кеш кнопок и `callback_data="giveaway:join"`.

### 3. Публичные API-эндпоинты (`backend/bot/app/web/webapp/giveaway.py`)

**Важно про почтовые сканеры:** Gmail, Outlook SafeLinks, корпоративные антивирусы и превью-боты автоматически выполняют `GET`/`HEAD`-запросы по всем ссылкам из писем. **Нельзя записывать участие в БД по `GET`-запросу.**

Добавить пару эндпоинтов без cookie-сессии:

- `GET /api/giveaway/email-join?token=...` — только читает и валидирует токен (`user_id`, совпадение `email_digest`, совпадение `slug == giveaway_slug(settings)`, `GIVEAWAY_ENABLED`, `not user.is_banned`) и возвращает текущий `GiveawayStatusOut` + `language` пользователя.
- `POST /api/giveaway/email-join` (body: `{"token": "..."}`) — переиспользует логику `giveaway_join_route`:
  1. Проверка `GIVEAWAY_ENABLED`, rate limit (`_enforce_webapp_rate_limit`) и валидности токена.
  2. Проверка подписки на Telegram-канал, если задан `GIVEAWAY_CHANNEL_CHAT_ID`.
  3. Вызов `record_giveaway_join(...)` и возврат `GiveawayStatusOut` с `join_state`.

Дополнительно на бэкенде:

- Добавить `/api/giveaway/email-join` в `WEBAPP_CSRF_EXEMPT_PATHS` в `backend/bot/app/web/webapp/constants.py` (защита обеспечивается подписанным токеном, как у `/api/notification-preferences/unsubscribe`).
- Зарегистрировать `RouteContract` для новых маршрутов и перегенерировать `docs/openapi.json` и `frontend/src/lib/api/openapi.generated.ts`.

### 4. Standalone-страница `/giveaway/join` на фронтенде

По аналогии с `/unsubscribe`:

- Зарегистрировать `GET /giveaway/join` → `index_route` в `backend/bot/app/web/webapp/routes.py`.
- Зарезервировать корень `giveaway` в:
  - `INFORMATION_PAGE_ROUTE_PATTERN` (`backend/bot/app/web/webapp/pages.py`);
  - `RESERVED_PAGE_ROOTS` (`frontend/src/lib/webapp/informationPages.ts`).
- В `frontend/src/main.ts` смонтировать новый Svelte 5 (runes-only, TypeScript) компонент, например `frontend/src/webapp/GiveawayEmailJoinApp.svelte`, с брендингом, i18n и отображением результата (статус участия, количество билетов, ссылка в Mini App).
- Добавить все новые текстовые ключи как минимум в `locales/ru.json` и `locales/en.json`.

## Нюансы и краевые случаи

1. **Авто-подтверждение vs кнопка подтверждения на странице:**
   - **Авто-`POST` в `onMount`**: настоящий 1 клик из письма; обычные `GET`/`HEAD` почтовые сканеры его не срабатывают.
   - **Отдельная кнопка «Подтвердить участие» на `/giveaway/join`**: 100% защита даже от корпоративных сканеров с headless-браузером (например, Outlook SafeLinks), но требует второго клика.
2. **Обязательная подписка на Telegram-канал (`GIVEAWAY_CHANNEL_CHAT_ID`):**
   - У пользователя привязан Telegram → сервер проверяет `getChatMember`; если не подписан, на странице сразу показывается ссылка на канал и кнопка «Проверить и участвовать».
   - Email-only аккаунт без привязанного Telegram → `join_state: "telegram_required"` и кнопка перехода в Mini App для привязки Telegram.
3. **Нет активной подписки:**
   - Участие фиксируется (как в Telegram), а на странице выводится подсказка активировать доступ, чтобы начислились билеты.
4. **Недействительная/устаревшая ссылка или выключенный розыгрыш:**
   - Невалидная подпись, смена email пользователя или другой `GIVEAWAY_SLUG` → понятное сообщение об устаревшей ссылке.
   - `GIVEAWAY_ENABLED = false` → сообщение о том, что розыгрыш неактивен.

## Проверка перед релизом

- Unit-тесты на генерацию/валидацию токена (валидный, подделанный, сменённый email, другой `slug`), маршруты `GET`/`POST /api/giveaway/email-join` и подстановку персональных URL в `EmailBroadcastChannelProvider`.
- Контрактные тесты OpenAPI и регенерация `docs/openapi.json` + `frontend/src/lib/api/openapi.generated.ts`.
- Проверка `GiveawayEmailJoinApp.svelte` на desktop/mobile и соблюдение Svelte runes-only / TypeScript / локализационных гейтов (`CONTRIBUTING.md`).
