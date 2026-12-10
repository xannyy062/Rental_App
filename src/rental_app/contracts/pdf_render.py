"""Bounded offline PDF rendering for the explicitly enabled local adapter."""

import json
from io import BytesIO
from pathlib import Path
from typing import Literal, cast

from PIL import Image, ImageDraw, ImageFont

type PdfKind = Literal["INITIAL", "FINAL"]
MAX_BYTES = 4 * 1024 * 1024
MAX_SNAPSHOT = 60_000
MAX_PAGES = 12
WIDTH, HEIGHT, MARGIN, LINE = 992, 1400, 68, 34
FONT_CANDIDATES = (
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("C:/Windows/Fonts/arial.ttf"),
)


def resolve_font(configured: Path | None) -> Path:
    candidates = FONT_CANDIDATES if configured is None else (configured,)
    for candidate in candidates:
        if candidate.is_file():
            ImageFont.truetype(str(candidate), 24)
            return candidate
    raise RuntimeError("The local PDF renderer requires a Cyrillic TrueType font")


def _safe(value: object, limit: int) -> str:
    if not isinstance(value, (str, int, float)):
        return "—"
    text = "".join(char for char in str(value) if char.isprintable() or char in "\t\n")
    if len(text) > limit:
        raise ValueError("PDF field exceeds the printable limits")
    return text


def _wrap(text: str, font: ImageFont.FreeTypeFont) -> list[str]:
    result: list[str] = []
    limit = WIDTH - 2 * MARGIN
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.expandtabs().split():
            candidate = f"{line} {word}" if line else word
            if font.getlength(candidate) <= limit:
                line = candidate
                continue
            if line:
                result.append(line)
            line = ""
            # Addresses and identifiers have bounded fields, but free text may be a long token.
            for character in word:
                if line and font.getlength(line + character) > limit:
                    result.append(line)
                    line = ""
                line += character
        result.append(line)
    return result


def render_contract(
    snapshot: str, kind: PdfKind, signature_marks: str | None, font_path: Path
) -> bytes:
    if len(snapshot) > MAX_SNAPSHOT:
        raise ValueError("PDF snapshot exceeds limit")
    data = cast(dict[str, object], json.loads(snapshot))
    terms_value = data.get("terms")
    terms = cast(dict[str, object], terms_value) if isinstance(terms_value, dict) else {}
    font = ImageFont.truetype(str(font_path), 24)
    heading_font = ImageFont.truetype(str(font_path), 31)
    tenant = data.get("tenant_name") or data.get("tenant_id")
    landlord = data.get("landlord_name") or data.get("landlord_id")
    raw_lines = [
        f"Номер заявки: {_safe(data.get('booking_id'), 80)}",
        f"Съёмщик: {_safe(tenant, 150)}",
        f"Рентье: {_safe(landlord, 150)}",
        f"Адрес жилья: {_safe(data.get('private_address'), 500)}",
        f"Период: {_safe(data.get('start_date'), 32)} — {_safe(data.get('end_date'), 32)}",
        f"Заезд: {_safe(data.get('checkin_at'), 80)}",
        f"Выезд: {_safe(data.get('checkout_at'), 80)}",
        f"Стоимость: {_safe(data.get('total_price'), 40)} {_safe(data.get('currency'), 12)}",
        "",
        f"Правила и условия: {_safe(terms.get('terms'), 5000)}",
        "",
    ]
    if kind == "FINAL":
        if signature_marks is None:
            raise ValueError("Final PDF lacks signature receipts")
        marks = cast(dict[str, object], json.loads(signature_marks))
        raw_lines.extend(
            [
                "Демонстрационные отметки подписания:",
                f"Съёмщик: {_safe(marks['tenant_signed_at'], 80)}",
                f"Рентье: {_safe(marks['landlord_signed_at'], 80)}",
            ]
        )
    else:
        raw_lines.append("Первоначальный договор без отметок подписания.")
    lines = [line for text in raw_lines for line in _wrap(text, font)]
    lines_per_page = (HEIGHT - 2 * MARGIN - 130) // LINE
    total_pages = max(1, (len(lines) + lines_per_page - 1) // lines_per_page)
    if total_pages > MAX_PAGES:
        raise ValueError("PDF page count exceeds limit")
    pages: list[Image.Image] = []
    try:
        for index in range(total_pages):
            page = Image.new("RGB", (WIDTH, HEIGHT), "white")
            pages.append(page)
            draw = ImageDraw.Draw(page)
            draw.text(
                (MARGIN, MARGIN),
                "Договор краткосрочной / долгосрочной аренды",
                "#172b45",
                heading_font,
            )
            draw.text(
                (MARGIN, MARGIN + 53),
                "Учебный режим. Юридической силы нет.",
                "#454545",
                font,
            )
            for position, line in enumerate(
                lines[index * lines_per_page : (index + 1) * lines_per_page]
            ):
                draw.text((MARGIN, MARGIN + 115 + position * LINE), line, "#141414", font)
            draw.text(
                (MARGIN, HEIGHT - MARGIN), f"Страница {index + 1} из {total_pages}", "#454545", font
            )
        with BytesIO() as output:
            pages[0].save(
                output,
                "PDF",
                save_all=True,
                append_images=pages[1:],
                resolution=120,
                quality=81,
                title="Rental App demo contract",
                author="Rental App",
            )
            rendered = output.getvalue()
        if len(rendered) > MAX_BYTES or not rendered.startswith(b"%PDF-"):
            raise ValueError("Invalid rendered PDF")
        return rendered
    finally:
        for page in pages:
            page.close()
