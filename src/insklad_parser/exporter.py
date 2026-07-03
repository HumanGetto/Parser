from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .db import fetch_products_for_export, fetch_stock_decrease_events


HEADERS = [
    "UID",
    "Название",
    "Категория",
    "Цена",
    "Валюта",
    "Остаток",
    "Артикул",
    "External ID",
    "Характеристики",
    "Краткое описание",
    "Полное описание",
    "Главное изображение",
    "Все изображения",
    "URL",
    "Обновлено в sitemap",
    "Обновлено в БД",
]

EVENT_HEADERS = [
    "Дата покупки",
    "Обнаружено парсером",
    "UID",
    "Название",
    "Категория",
    "Цена",
    "Было",
    "Стало",
    "Купили/списали",
    "URL",
    "Run ID",
]


def flatten_characteristics(value: Any) -> str:
    if not isinstance(value, list):
        return ""
    pairs = []
    for item in value:
        if isinstance(item, dict):
            title = item.get("title")
            char_value = item.get("value")
            if title or char_value:
                pairs.append(f"{title or ''}: {char_value or ''}".strip(": "))
    return "; ".join(pairs)


def flatten_gallery(value: Any) -> str:
    if not isinstance(value, list):
        return ""
    return "\n".join(item.get("img", "") for item in value if isinstance(item, dict) and item.get("img"))


def as_excel_datetime(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    return value


def event_row(event: dict[str, Any]) -> list[Any]:
    return [
        as_excel_datetime(event.get("purchase_date")),
        as_excel_datetime(event.get("detected_at")),
        event.get("product_uid"),
        event.get("title"),
        event.get("category_slug"),
        event.get("price"),
        event.get("previous_quantity"),
        event.get("new_quantity"),
        event.get("quantity_delta"),
        event.get("url"),
        str(event.get("run_id")),
    ]


def event_key(values: list[Any] | tuple[Any, ...]) -> tuple[str, str] | None:
    if len(values) < 11 or values[2] in (None, "") or values[10] in (None, ""):
        return None
    return str(values[10]), str(values[2])


def style_events_sheet(sheet) -> None:
    header_fill = PatternFill("solid", fgColor="C0392B")
    header_font = Font(bold=True, color="FFFFFF")
    for index, header in enumerate(EVENT_HEADERS, start=1):
        cell = sheet.cell(row=1, column=index, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:K{max(sheet.max_row, 1)}"

    widths = {
        "A": 22,
        "B": 22,
        "C": 18,
        "D": 42,
        "E": 24,
        "F": 12,
        "G": 10,
        "H": 10,
        "I": 16,
        "J": 65,
        "K": 38,
    }
    for column, width in widths.items():
        sheet.column_dimensions[column].width = width

    for row in sheet.iter_rows(min_row=2, max_col=len(EVENT_HEADERS)):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=cell.column_letter in {"D", "J"})
        row[0].number_format = "yyyy-mm-dd hh:mm"
        row[1].number_format = "yyyy-mm-dd hh:mm"
        row[5].number_format = '#,##0.00'


def export_products(database_url: str | None, output: str | Path, only_in_stock: bool = False) -> Path:
    products = fetch_products_for_export(database_url, only_in_stock=only_in_stock)
    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Товары"
    sheet.append(HEADERS)

    for product in products:
        sheet.append(
            [
                product.get("uid"),
                product.get("title"),
                product.get("category_slug"),
                product.get("price"),
                product.get("currency"),
                product.get("quantity"),
                product.get("sku"),
                product.get("external_id"),
                flatten_characteristics(product.get("characteristics")),
                product.get("short_description"),
                product.get("full_description"),
                product.get("main_image_url"),
                flatten_gallery(product.get("gallery")),
                product.get("url"),
                as_excel_datetime(product.get("sitemap_lastmod")),
                as_excel_datetime(product.get("updated_at")),
            ]
        )

    header_fill = PatternFill("solid", fgColor="F28C28")
    header_font = Font(bold=True, color="FFFFFF")
    for cell in sheet[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions

    widths = {
        "A": 16,
        "B": 38,
        "C": 24,
        "D": 12,
        "E": 10,
        "F": 10,
        "G": 16,
        "H": 22,
        "I": 45,
        "J": 45,
        "K": 70,
        "L": 45,
        "M": 55,
        "N": 65,
        "O": 22,
        "P": 22,
    }
    for column, width in widths.items():
        sheet.column_dimensions[column].width = width

    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=cell.column_letter in {"I", "J", "K", "M"})
        row[3].number_format = '#,##0.00'
        row[14].number_format = "yyyy-mm-dd hh:mm"
        row[15].number_format = "yyyy-mm-dd hh:mm"

    for index in range(1, len(HEADERS) + 1):
        letter = get_column_letter(index)
        if letter not in widths:
            sheet.column_dimensions[letter].width = 18

    workbook.save(output_path)
    return output_path.resolve()


def export_stock_decrease_events(database_url: str | None, output: str | Path, limit: int = 1000) -> Path:
    events = fetch_stock_decrease_events(database_url, limit=limit)
    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if output_path.exists():
        workbook = load_workbook(output_path)
        sheet = workbook["Покупки"] if "Покупки" in workbook.sheetnames else workbook.create_sheet("Покупки")
    else:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Покупки"

    style_events_sheet(sheet)

    existing_rows: dict[tuple[str, str], int] = {}
    for row_index in range(2, sheet.max_row + 1):
        values = [sheet.cell(row=row_index, column=column).value for column in range(1, len(EVENT_HEADERS) + 1)]
        key = event_key(values)
        if key:
            existing_rows[key] = row_index

    for event in events:
        values = event_row(event)
        key = event_key(values)
        if key and key in existing_rows:
            row_index = existing_rows[key]
            for column, value in enumerate(values, start=1):
                sheet.cell(row=row_index, column=column, value=value)
        else:
            sheet.append(values)

    style_events_sheet(sheet)

    workbook.save(output_path)
    return output_path.resolve()
