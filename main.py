from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

from extraer_arrobas import (
    BASE_DIR,
    USER_DATA_DIR,
    chat_subtitle_titles,
    wait_for_whatsapp_ready,
)


OUTPUT_FILE = BASE_DIR / f"contactos_no_guardados_{datetime.now():%Y%m%d_%H%M%S}.csv"

PHONE_PATTERN = re.compile(r"(?<!\d)(?:\+\s*)?\d[\d\s().-]{5,}\d(?!\d)")


def phone_numbers(text: str) -> set[str]:
    """Devuelve teléfonos plausibles, normalizados para quitar duplicados."""
    found: set[str] = set()
    for value in PHONE_PATTERN.findall(text or ""):
        digits = re.sub(r"\D", "", value)
        # E.164 permite como máximo 15 dígitos. Siete evita confundir horas/fechas.
        if 7 <= len(digits) <= 15:
            found.add(("+" if value.lstrip().startswith("+") else "") + digits)
    return found


def active_group_unsaved_numbers(page) -> set[str]:
    """Extrae los números NO guardados del grupo abierto.

    El subtítulo del encabezado del chat (chat-subtitle) tiene un atributo
    title con el tooltip que lista a TODOS los miembros del grupo: los
    contactos guardados aparecen con su nombre y los NO guardados con su
    número, así que los números de ahí son exactamente los que buscamos."""
    found: set[str] = set()

    try:
        page.wait_for_selector('[data-testid="chat-subtitle"]', state="visible", timeout=5_000)
    except PlaywrightTimeoutError:
        pass

    found.update(phone_numbers(chat_subtitle_titles(page)))
    return found


def write_csv(numbers: set[str]) -> None:
    with OUTPUT_FILE.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["telefono"])
        for number in sorted(numbers):
            writer.writerow([number])


def main() -> None:
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(str(USER_DATA_DIR), headless=False)
        try:
            page = next(
                (pg for pg in context.pages if "whatsapp.com" in pg.url),
                context.pages[0] if context.pages else None,
            )
            if page is None:
                page = context.new_page()
            page.bring_to_front()
            page.goto("https://web.whatsapp.com", wait_until="domcontentloaded")
            wait_for_whatsapp_ready(page)

            print("Inicia sesión con el QR si WhatsApp lo pide.")
            found: set[str] = set()
            while True:
                input("Abre el grupo en WhatsApp Web y, cuando esté abierto, pulsa ENTER... ")
                try:
                    found = active_group_unsaved_numbers(page)
                    break
                except RuntimeError as error:
                    print(f"\n{error}")
                    print("Espera a que WhatsApp Web cargue por completo y abre el grupo.")
            write_csv(found)
            print(f"\nListo: {len(found)} números no guardados exportados.")
            print(f"Archivo: {OUTPUT_FILE}")
            input("Pulsa ENTER para cerrar el navegador... ")
        finally:
            context.close()


if __name__ == "__main__":
    main()
