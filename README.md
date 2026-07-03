# Парсер insklad-nt.ru

Консольная утилита собирает товарные позиции с `https://insklad-nt.ru/`, сохраняет их в Postgres и при необходимости выгружает данные в Excel.

Что собирается:

- URL товара, UID, название, категория.
- Цена, валюта, остаток.
- Описания, характеристики, варианты, изображения.
- Сырой JSON товара из Tilda в поле `raw`.
- Снимок товара на каждый запуск в `product_snapshots`.
- События уменьшения остатка в `stock_decrease_events`: если было 430, а стало 428, записывается событие на 2 штуки.
- Дата покупки в `stock_decrease_events.purchase_date` и Excel-листе `Покупки`.

Важно: публичный сайт показывает остатки, но не раскрывает сам заказ и клиента. Поэтому событие уменьшения остатка означает “товар, вероятно, купили или забронировали”, а дата покупки - это дата и время, когда парсер обнаружил уменьшение остатка. Реальные оформленные заказы покупателей Tilda не отдаёт публично; для них нужен доступ к админке Tilda, API/CRM-интеграция или почтовый ящик, куда приходят заявки.

## Установка

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

Создайте `.env` из примера:

```powershell
Copy-Item .env.example .env
```

Затем укажите свою строку подключения к Postgres:

```text
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/insklad
```

## Команды

Создать таблицы:

```powershell
insklad-parser init-db
```

Проверочный сбор первых 20 товаров:

```powershell
insklad-parser sync --limit 20
```

Добрать только товары, которых ещё нет в базе:

```powershell
insklad-parser sync --missing-only
```

Полный сбор:

```powershell
insklad-parser sync
```

Первый сбор создаёт начальную базу остатков. Начиная со второго сбора, если остаток товара уменьшился, утилита выводит это в консоль и сохраняет событие в таблицу `stock_decrease_events`.

Показать последние найденные уменьшения остатков:

```powershell
insklad-parser events --limit 50
```

Выгрузить найденные уменьшения остатков в Excel:

```powershell
insklad-parser export-events --output outputs\insklad_stock_decreases.xlsx
```

Если файл уже существует, команда обновляет лист `Покупки`: новые события добавляются, уже известные строки обновляются по `Run ID + UID`. Остальные листы и дополнительные колонки справа не удаляются.

Постоянно проверять сайт каждые 15 минут:

```powershell
insklad-parser watch --interval-minutes 15 --export-events outputs\insklad_stock_decreases.xlsx
```

Если сайт иногда отвечает таймаутом, увеличьте таймаут и количество повторов:

```powershell
insklad-parser watch --interval-minutes 15 --timeout 60 --retries 5 --retry-delay 5 --export-events outputs\insklad_stock_decreases.xlsx
```

Экспорт в Excel:

```powershell
insklad-parser export --output outputs\insklad_products.xlsx
```

Сбор и экспорт одной командой:

```powershell
insklad-parser run-all --output outputs\insklad_products.xlsx
```

Только товары с положительным или неизвестным остатком:

```powershell
insklad-parser export --only-in-stock --output outputs\insklad_in_stock.xlsx
```

## Таблицы

- `products` - текущее состояние товара.
- `product_snapshots` - история значений по каждому запуску.
- `stock_decrease_events` - товары, у которых остаток уменьшился между проверками.
- `parse_runs` - журнал запусков.
- `scrape_errors` - ошибки отдельных URL.

## Примечания

Источник списка товаров - `https://insklad-nt.ru/sitemap-store.xml`. На момент проверки сайт отдаёт 5 частей sitemap и товарные страницы содержат JSON-переменную `product`, из которой берутся основные данные.
