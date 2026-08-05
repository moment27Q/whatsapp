"""Exporta a CSV los números no guardados visibles en WhatsApp Web.

El script usa la sesión local de WhatsApp Web. No envía la agenda ni los
mensajes a ningún servidor: el CSV se crea junto a este archivo.
"""

from __future__ import annotations

import csv
import re
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError, sync_playwright


BASE_DIR = Path(__file__).resolve().parent
USER_DATA_DIR = BASE_DIR / "whatsapp_session"
OUTPUT_FILE = BASE_DIR / f"contactos_no_guardados_{datetime.now():%Y%m%d_%H%M%S}.csv"

# Un teléfono puede aparecer como +51 999 999 999, 51999999999, etc.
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


def visible_contact_data(page: Page) -> set[str]:
    """Lee sólo etiquetas y nombres mostrados por WhatsApp, no el texto de mensajes."""
    values = page.locator("[title], [aria-label]").evaluate_all(
        """els => els.flatMap(e => [e.getAttribute('title') || '',
                                     e.getAttribute('aria-label') || ''])"""
    )
    return phone_numbers("\n".join(values))


def scroll_chat_list_to_end(page: Page) -> None:
    """Carga los chats que WhatsApp virtualiza mientras se desplaza la lista."""
    page.evaluate(
        """() => {
            const candidates = [...document.querySelectorAll('[role=list], [role=grid]')];
            window.__waChatList = candidates.sort((a, b) => b.scrollHeight - a.scrollHeight)[0] || null;
        }"""
    )
    previous = -1
    for _ in range(80):
        current = page.evaluate(
            """() => {
                const el = window.__waChatList;
                if (!el) return 0;
                el.scrollTop += Math.max(450, el.clientHeight * .8);
                return el.scrollTop;
            }"""
        )
        time.sleep(0.25)
        if current == previous:
            break
        previous = current


def scan_group_panels(page: Page) -> set[str]:
    """Abre cada conversación visible e intenta leer su panel de información.

    WhatsApp muestra los números (en vez de los nombres) para participantes no
    guardados. Si cambia la interfaz, la exportación de chats directos sigue
    funcionando y el programa indica el número encontrado.
    """
    numbers: set[str] = set()
    seen: set[str] = set()

    for _ in range(60):
        rows = page.locator('div[role="listitem"]')
        count = rows.count()
        for index in range(count):
            row = rows.nth(index)
            try:
                label = (row.get_attribute("aria-label") or "") + " " + (row.inner_text() or "")
                key = label.strip()
                if not key or key in seen:
                    continue
                seen.add(key)
                row.click(timeout=1_500)
                page.wait_for_timeout(250)

                header = page.locator('[data-testid="conversation-header"]')
                if header.count() == 0:
                    continue
                header.click(timeout=1_500)
                page.wait_for_timeout(300)

                # Un panel de grupo contiene normalmente el texto “Group info”.
                panel_text = page.locator("body").inner_text(timeout=1_500)
                if "Group info" in panel_text or "Información del grupo" in panel_text:
                    numbers.update(visible_contact_data(page))
                page.keyboard.press("Escape")
                page.wait_for_timeout(150)
            except PlaywrightTimeoutError:
                # Una fila puede desaparecer al cargarse nuevos chats; se omite.
                continue

        before = page.evaluate(
            """() => {
                const el = window.__waChatList;
                if (!el) return 0;
                const old = el.scrollTop;
                el.scrollTop += Math.max(450, el.clientHeight * .8);
                return old;
            }"""
        )
        page.wait_for_timeout(350)
        after = page.evaluate("() => window.__waChatList ? window.__waChatList.scrollTop : 0")
        if after == before:
            break
    return numbers


def scan_open_group(page: Page) -> set[str]:
    """Extrae los números no guardados del grupo abierto actualmente."""
    try:
        page.locator('[data-testid="conversation-header"]').click(timeout=3_000)
    except PlaywrightTimeoutError as error:
        raise RuntimeError(
            "No pude abrir la información del chat. Abre primero el grupo que quieres exportar."
        ) from error
    page.wait_for_timeout(500)

    drawer = page.locator('[data-testid="drawer-right"]').first
    if drawer.count() == 0:
        raise RuntimeError("No se abrió la información del grupo. Inténtalo de nuevo con el grupo abierto.")

    numbers: set[str] = set()
    # Selecciona el contenedor desplazable más largo dentro del panel de grupo.
    child_index = drawer.locator("*").evaluate_all(
        """els => {
            let best = 0, bestOverflow = 0;
            els.forEach((el, index) => {
                const overflow = el.scrollHeight - el.clientHeight;
                if (overflow > bestOverflow) [best, bestOverflow] = [index, overflow];
            });
            return best;
        }"""
    )
    participant_list = drawer.locator("*").nth(child_index)
    for _ in range(80):
        # En el panel, los contactos no guardados se muestran como número.
        numbers.update(phone_numbers(drawer.inner_text()))
        numbers.update(visible_contact_data(page))
        before, after = participant_list.evaluate(
            """el => {
                const before = el.scrollTop;
                el.scrollTop += Math.max(350, el.clientHeight * .8);
                return [before, el.scrollTop];
            }"""
        )
        page.wait_for_timeout(200)
        if after == before:
            break
    numbers.update(visible_contact_data(page))
    page.keyboard.press("Escape")
    return numbers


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
            page = context.pages[0] if context.pages else context.new_page()
            page.goto("https://web.whatsapp.com", wait_until="domcontentloaded")

            print("Inicia sesión con el QR si WhatsApp lo pide.")
            input(
                "Para un solo grupo, ábrelo ahora en WhatsApp Web. "
                "Cuando esté abierto, pulsa ENTER para continuar... "
            )

            group_name = input(
                "Escribe cualquier texto para exportar sólo el grupo abierto; "
                "deja vacío para revisar todos los chats y grupos: "
            ).strip()
            if group_name:
                numbers = scan_open_group(page)
            else:
                # Los números de chats directos no guardados aparecen en sus etiquetas.
                numbers = visible_contact_data(page)
                scroll_chat_list_to_end(page)
                numbers.update(visible_contact_data(page))
                numbers.update(scan_group_panels(page))
            write_csv(numbers)

            print(f"\nListo: {len(numbers)} números exportados.")
            print(f"Archivo: {OUTPUT_FILE}")
            input("Pulsa ENTER para cerrar el navegador... ")
        finally:
            context.close()


if __name__ == "__main__":
    main()
