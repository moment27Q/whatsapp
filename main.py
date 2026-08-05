from __future__ import annotations

import csv
import re
import time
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
GROUP_SUBTITLE_RE = re.compile(r"\b(grupo|group)\b|miembro|member", re.IGNORECASE)
CHAT_ROW = '[data-testid="chat-list"] [data-testid="cell-frame-container"]'


def phone_numbers(text: str) -> set[str]:
    """Devuelve teléfonos plausibles, normalizados para quitar duplicados."""
    found: set[str] = set()
    for value in PHONE_PATTERN.findall(text or ""):
        digits = re.sub(r"\D", "", value)
        # E.164 permite como máximo 15 dígitos. Siete evita confundir horas/fechas.
        if 7 <= len(digits) <= 15:
            found.add(("+" if value.lstrip().startswith("+") else "") + digits)
    return found


def get_chat_list_scrollable(page):
    """El contenedor con scroll dentro del panel de la lista de chats."""
    candidates = page.locator('[data-testid="chat-list"], [data-testid="chat-list"] *')
    index = candidates.evaluate_all(
        """els => {
            let best = 0, bestOverflow = -1;
            els.forEach((el, i) => {
                const overflow = el.scrollHeight - el.clientHeight;
                if (overflow > bestOverflow) [best, bestOverflow] = [i, overflow];
            });
            return best;
        }"""
    )
    return candidates.nth(index)


def is_group_conversation(page) -> bool:
    """Confirma que la conversación abierta es un grupo (no un chat 1 a 1)."""
    try:
        text = page.locator('[data-testid="chat-subtitle"]').first.inner_text(timeout=2_000) or ""
        if GROUP_SUBTITLE_RE.search(text):
            return True
    except Exception:
        pass
    return False


def read_open_group_numbers(page) -> set[str]:
    """Espera a que cargue el tooltip de miembros del grupo abierto y extrae
    los números NO guardados.

    El atributo title del chat-subtitle lista a todos los miembros: los
    guardados con nombre, los NO guardados con su número (o su @, que no se
    extrae). Tarda unos segundos en poblarse, así que se hace polling con
    hover sobre el subtítulo."""
    text = ""
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        text = chat_subtitle_titles(page)
        if "," in text or "+" in text:
            break
        try:
            page.locator('[data-testid="chat-subtitle"]').first.hover(force=True, timeout=500)
        except Exception:
            pass
        page.wait_for_timeout(500)
    return phone_numbers(text)


def scan_chats(page) -> set[str]:
    """Recorre la lista de chats (haciendo scroll), abre cada fila y extrae
    los números no guardados de los grupos."""
    found: set[str] = set()
    seen: set[str] = set()

    for _ in range(2000):
        rows = page.locator(CHAT_ROW)
        count = rows.count()
        for i in range(count):
            try:
                name = rows.nth(i).locator('[data-testid="cell-frame-title"]').inner_text(timeout=800)
                name = (name or "").strip()
            except Exception:
                name = ""
            if not name or name in seen:
                continue
            seen.add(name)
            try:
                rows.nth(i).scroll_into_view_if_needed(timeout=1_500)
                rows.nth(i).click(timeout=2_000)
            except Exception:
                continue
            page.wait_for_timeout(500)
            try:
                page.wait_for_selector('[data-testid="chat-subtitle"]', state="visible", timeout=5_000)
            except PlaywrightTimeoutError:
                continue
            if not is_group_conversation(page):
                continue
            before = len(found)
            nums = read_open_group_numbers(page)
            found.update(nums)
            added = len(found) - before
            if added:
                print(f"  + {name}: +{added} números ({len(found)} total)", flush=True)

        try:
            container = get_chat_list_scrollable(page)
            before, after = container.evaluate(
                """el => {
                    const before = el.scrollTop;
                    el.scrollTop += Math.max(350, el.clientHeight * .8);
                    return [before, el.scrollTop];
                }"""
            )
            page.wait_for_timeout(300)
        except Exception:
            break
        if after == before:
            break
    return found


def open_archived(page) -> bool:
    """Pulsa la fila 'Archivados' para ver los chats archivados."""
    for selector in (CHAT_ROW, '[data-testid="drawer-left"] [role="button"]'):
        rows = page.locator(selector)
        for i in range(rows.count()):
            try:
                text = (rows.nth(i).inner_text(timeout=500) or "").lower()
            except Exception:
                continue
            if "archivad" in text:
                try:
                    rows.nth(i).scroll_into_view_if_needed(timeout=1_500)
                    rows.nth(i).click(timeout=2_000)
                    page.wait_for_timeout(800)
                    return True
                except Exception:
                    return False
    return False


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
            input(
                "Cuando la lista de chats esté cargada, pulsa ENTER para "
                "recorrer TODOS tus grupos (no toques el navegador)... "
            )

            found: set[str] = set()
            print("Escaneando grupos de la lista principal...")
            try:
                found.update(scan_chats(page))
            except Exception as error:
                print(f"Aviso en lista principal: {error}")
            print(f"Lista principal: {len(found)} números")

            print("Abriendo chats archivados...")
            if open_archived(page):
                try:
                    found.update(scan_chats(page))
                except Exception as error:
                    print(f"Aviso en archivados: {error}")

            write_csv(found)
            print(f"\nListo: {len(found)} números no guardados exportados.")
            print(f"Archivo: {OUTPUT_FILE}")
            input("Pulsa ENTER para cerrar el navegador... ")
        finally:
            context.close()


if __name__ == "__main__":
    main()
