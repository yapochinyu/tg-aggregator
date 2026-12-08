# TG Aggregator

Локальное приложение для чтения подписок Telegram. Оно объединяет посты об одном сюжете,
показывает краткую суть, оценку интереса и источники. Отдельные вкладки собирают вакансии и
стажировки, хакатоны, ивенты и соревнования. На карточках можно ставить закладки и 👍/👎.

Посты, результаты и история запусков хранятся в SQLite. Генерация и поиск по смыслу работают
через локальный сервер моделей. Интерфейс на русском, команды ниже приведены для PowerShell
в Windows.

## 1. Установите зависимости

Установите [uv](https://docs.astral.sh/uv/getting-started/installation/), скачайте или клонируйте
репозиторий и откройте PowerShell в его корне. uv установит Python версии из `.python-version`
и зависимости из `uv.lock`.

```powershell
uv sync --locked
```

Для отдельного окна в Windows установите также `uv sync --locked --extra native`.
Браузерный режим работает без этого дополнения.

## 2. Подключите модели

Приложение подключается к OpenAI-совместимому API. Генерация требует поддержки JSON Schema
через `/v1/chat/completions`, а поиск — векторов из 1024 чисел через `/v1/embeddings`.
Модели для этих двух задач можно выбирать отдельно. При смене модели эмбеддингов используйте
новую базу или пересчитайте векторы существующей базы.

### Готовый API

Скопируйте [шаблон настроек](config/models.local.example.yaml) в `config/models.local.yaml`.
Задайте `base_url` и имена `chat_model` и `embedding_model` из `GET /v1/models`. Если
эмбеддинги выдаёт другой сервер, задайте также `embedding_base_url`.

Для API с Bearer-аутентификацией укажите `NEWSAGG_LLM_API_KEY` в `.env` или окружении.
Отдельный ключ эмбеддингов задаётся через `NEWSAGG_EMBEDDING_API_KEY`. При общем адресе
сервера используется ключ генерации, если отдельный ключ не задан.

### Локальные модели через llama.cpp

Скачайте [llama.cpp](https://github.com/ggml-org/llama.cpp/releases) для вашей системы и выберите
совместимые GGUF-модели. Скопируйте [шаблон пресета](config/llama-models.example.ini) и
подставьте свои пути к GGUF в строки `model =`. Ссылки на пример рабочего комплекта есть в шаблоне.
Если измените имена секций в INI, укажите те же имена в `config/models.local.yaml`.

```powershell
if (-not (Test-Path config/llama-models.local.ini)) {
    Copy-Item config/llama-models.example.ini config/llama-models.local.ini
}
notepad config/llama-models.local.ini
```

Запустите сервер в отдельном PowerShell из корня проекта. Замените путь к `llama-server.exe`
на свой и оставьте это окно открытым.

```powershell
& 'C:/llama.cpp/llama-server.exe' --host 127.0.0.1 --port 8080 --models-preset config/llama-models.local.ini --models-max 2 --jinja --offline --sleep-idle-seconds 300
```

Для автозапуска скопируйте `config/models.local.example.yaml` в `config/models.local.yaml`,
раскомментируйте блок `launch` и укажите пути к серверу и пресету. В таком режиме приложение
запустит llama.cpp по кнопке «Обработать». Синтаксис пресетов и опции сервера описаны в
[документации llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#using-multiple-models).

### Проверка подключения

Проверьте модели перед обработкой. Команда проверит список моделей, структурированный ответ и
длину пробного вектора.

```powershell
uv run --locked newsagg check-connections --models
```

## 3. Попробуйте на демо-данных

Этот сценарий использует отдельную базу и работает без Telegram. После обработки откройте
[http://127.0.0.1:8766](http://127.0.0.1:8766). Исходные примеры видны во вкладке «Оригиналы»,
а анонсы хакатона и соревнования появятся во вкладке «События».

```powershell
uv run --locked newsagg seed-demo --db data/demo.db
uv run --locked newsagg run --no-fetch --db data/demo.db
uv run --locked newsagg ui --browser --port 8766 --db data/demo.db
```

Чтобы просто открыть окно и посмотреть исходные демо-посты, можно пропустить команду
`run --no-fetch`. В браузерном режиме сервер останавливается по Ctrl+C.

## 4. Подключите свой Telegram

Получите `api_id` и `api_hash` для своего аккаунта в разделе **API development tools** на
[my.telegram.org](https://my.telegram.org). Агрегатор подключается к подпискам пользователя
через Telethon. Инструкция Telegram по получению реквизитов доступна
[здесь](https://core.telegram.org/api/obtaining_api_id).

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Заполните `TG_API_ID` и `TG_API_HASH`. Если Telegram недоступен напрямую, раскомментируйте
`TG_PROXY` и укажите адрес своего SOCKS5, SOCKS4 или HTTP-прокси. Например, для работающего
локального SOCKS5 на порту 10808 подойдёт `socks5://127.0.0.1:10808`. Переменные окружения
имеют приоритет над значениями в `.env`.

```powershell
uv run --locked newsagg telegram-login
uv run --locked newsagg check-connections --telegram
```

Введите в терминале номер телефона, код Telegram и пароль двухэтапной проверки, если он
включён. Сеанс сохранится в `data/telegram.session`. Этот файл даёт доступ к аккаунту.
Храните его вместе с `.env` только у себя. Проверка подключения делает запрос авторизации
без загрузки постов.

## 5. Запустите приложение

Для браузера выполните `uv run --locked newsagg ui --browser` и откройте
[http://127.0.0.1:8765](http://127.0.0.1:8765).
Для окна Windows с установленным дополнением `native` выполните `uv run --locked --extra native newsagg`.
После установки дополнения можно создать ярлык на рабочем столе.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\create_shortcut.ps1
```

1. Во вкладке «Настройки» обновите список каналов из Telegram и включите нужные.
   Для каналов, посвящённых найму, используйте режим «вакансии». Анонсы для вкладки
   «События» ищутся в подключённых каналах с обычным режимом.
2. Нажмите «Обработать». По умолчанию приложение загружает непрочитанные посты и отмечает
   загруженное прочитанным только после сохранения полного непрочитанного набора канала.
   Чтобы сохранить отметки Telegram, выставьте `mark_read: false` в блоке `telegram`
   файла [`config/app.yaml`](config/app.yaml) и перезапустите приложение.
3. В «Событиях» выберите тип и период. Название открывает страницу регистрации или анонса.
   Если прямой ссылки нет, открывается исходный пост. Сохранённые карточки видны в «Закладках».

Для обработки без окна есть `uv run --locked newsagg run`. В существующей базе первый запуск
после обновления также разберёт события в сохранённых постах. Это может занять больше времени.

## Если что-то не запустилось

- **Имя модели отсутствует в `/v1/models`.** Проверьте секции пресета и имена в настройках приложения.
- **Проверка эмбеддингов не проходит.** Проверьте размер вектора, режим эмбеддингов и pooling
  для выбранной модели. Если сервер отдельный, перепроверьте его адрес и ключ.
- **Telegram не отвечает.** Проверьте доступность сети, адрес прокси и результат
  `newsagg check-connections --telegram`. При потере сессии повторите `telegram-login`.
- **Интерфейс открылся, но обработка остановилась.** Подробности есть во вкладке «Запуски»
  и в `logs/newsagg.log`.

## Разработка

```powershell
uv run --locked pytest -q
uv run --locked pytest tests/acceptance -q
uv run --locked ruff check .
uv run --locked mypy src
```

Тесты используют временную SQLite и подмены Telegram и моделей. Описание архитектуры и схемы
данных находится в [дизайн-документе](docs/DESIGN.md), решения с причинами собраны
в [ADR](docs/adr/), пример ленты есть в [примере страницы](docs/examples/page-example.md).
