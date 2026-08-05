from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright


BASE_DIR = Path(__file__).resolve().parent
USER_DATA_DIR = BASE_DIR / "whatsapp_session"
OUTPUT_FILE = BASE_DIR / f"arrobas_grupo_{datetime.now():%Y%m%d_%H%M%S}.csv"
HANDLE_PATTERN = re.compile(r"(?<![\w@])@([\w.-]{3,64})(?![\w.-])", re.UNICODE)

MAX_SCROLL_ITERATIONS = 1000
STAGNANT_ROUNDS_TO_STOP = 3
PROFILE_MARKERS = ("perfil", "profile", "contacto", "contact")


def handles(text: str) -> set[str]:
    return {f"@{match}" for match in HANDLE_PATTERN.findall(text or "")}


def drawer_heading_text(page) -> str:
    """Lee el título del panel derecho (ej. 'Datos del grupo' vs 'Información del perfil')."""
    try:
        header = page.locator(
            '[data-testid="drawer-right"] header, '
            '[data-testid="drawer-right"] h1, '
            '[data-testid="drawer-right"] [role="heading"]'
        ).first
        return (header.inner_text(timeout=1_000) or "").strip()
    except PlaywrightTimeoutError:
        return ""


def is_showing_contact_profile(page) -> bool:
    text = drawer_heading_text(page).lower()
    return any(marker in text for marker in PROFILE_MARKERS)


def force_close_right_panel(page) -> None:
    """Cierra a la fuerza cualquier panel abierto (grupo o perfil de contacto)."""
    for _ in range(4):
        if page.locator('[data-testid="drawer-right"]').count() == 0:
            return
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        page.wait_for_timeout(300)


def wait_for_whatsapp_ready(page, timeout: int = 120_000) -> None:
    """Espera a que WhatsApp Web termine de cargar (o muestre el QR) antes de pedir ENTER."""
    page.wait_for_selector(
        '[data-testid="chat-list"], [data-testid="conversation-panel-wrapper"], '
        '#main, [data-testid="qrcode"], [data-testid="wa-web-loading-screen"]',
        state="attached",
        timeout=timeout,
    )
    try:
        page.wait_for_selector(
            '[data-testid="wa-web-loading-screen"]', state="detached", timeout=timeout
        )
    except PlaywrightTimeoutError:
        pass


def conversation_header(page):
    """Localiza la cabecera del chat abierto, con alternativas por si
    WhatsApp cambia el data-testid."""
    return page.locator(
        '[data-testid="conversation-header"], '
        '[data-testid="conversation-panel-wrapper"] header, '
        '#main header'
    ).first


def open_group_info(page) -> None:
    force_close_right_panel(page)

    last_error: Exception | None = None
    for _ in range(5):
        # Esperar a que exista UNA conversación abierta y su cabecera sea
        # visible. Si WhatsApp Web aún está recargando, esto aguanta.
        try:
            page.wait_for_selector(
                '[data-testid="conversation-header"], '
                '[data-testid="conversation-panel-wrapper"] header, '
                '#main header',
                state="visible",
                timeout=15_000,
            )
        except (PlaywrightTimeoutError, AttributeError) as error:
            last_error = error
            force_close_right_panel(page)
            page.wait_for_timeout(400)
            continue

        try:
            header = conversation_header(page)
            header.click(timeout=3_000)
            page.wait_for_timeout(600)
        except (PlaywrightTimeoutError, AttributeError) as error:
            last_error = error
            force_close_right_panel(page)
            page.wait_for_timeout(400)
            continue

        # Si lo que se abrió es un perfil de contacto (arrastrado de una
        # sesión anterior) en vez del grupo, se cierra y se reintenta.
        if not is_showing_contact_profile(page):
            return
        force_close_right_panel(page)
        page.wait_for_timeout(400)

    raise RuntimeError(
        "No encontré la cabecera de un chat abierto. "
        "Espera a que WhatsApp Web termine de cargar y abre el grupo de nuevo."
    ) from last_error


def get_drawer(page):
    drawer = page.locator('[data-testid="drawer-right"]').last
    if drawer.count() == 0:
        raise RuntimeError("No se pudo abrir la información del grupo.")
    return drawer


FULL_LIST_PATTERN = re.compile(r"ver\s+(todos|los\s+\d+)|see\s+all|view\s+all", re.IGNORECASE)


def expand_full_member_list(page) -> None:
    """Abre la lista completa de miembros si el grupo es grande, pulsando el
    enlace tipo 'Ver todos (34 más)' / 'See all'.

    Se pulsa el elemento visible con el texto más corto (el propio enlace,
    no su contenedor) y todo se busca dentro del panel drawer-right para no
    hacer click en otra parte de la página."""
    drawer_scope = page.locator('[data-testid="drawer-right"]')
    for _ in range(5):
        best = None
        best_len = None
        sources = [
            drawer_scope.locator(
                '[data-testid="cell-frame-container"], [role="listitem"]'
            ).filter(has_text=FULL_LIST_PATTERN),
            drawer_scope.get_by_text(FULL_LIST_PATTERN),
        ]
        for source in sources:
            for i in range(source.count()):
                try:
                    el = source.nth(i)
                    if not el.is_visible():
                        continue
                    text = el.inner_text(timeout=800)
                    if best_len is None or len(text) < best_len:
                        best, best_len = el, len(text)
                except PlaywrightTimeoutError:
                    continue
        if best is None:
            break
        try:
            best.click(timeout=1_500)
            page.wait_for_timeout(800)
        except PlaywrightTimeoutError:
            break


def get_scrollable_participant_list(page):
    scrollables = page.locator('[data-testid="drawer-right"], [data-testid="drawer-right"] *')
    scroll_index = scrollables.evaluate_all(
        """els => {
            let best = 0, bestOverflow = -1;
            els.forEach((el, index) => {
                const overflow = el.scrollHeight - el.clientHeight;
                if (overflow > bestOverflow) [best, bestOverflow] = [index, overflow];
            });
            return best;
        }"""
    )
    return scrollables.nth(scroll_index)


def reopen_group_panel(page) -> None:
    """Reabre la información del grupo y, si hace falta, la lista completa."""
    open_group_info(page)
    expand_full_member_list(page)


def active_group_handles(page) -> set[str]:
    """Extrae los @ de los miembros del grupo abierto.

    Fuente principal: el subtítulo del encabezado del chat (chat-subtitle)
    tiene un atributo title con el tooltip que lista a TODOS los miembros con
    sus @ — está siempre en el DOM, no hace falta abrir nada.
    Fuente de apoyo: barrido de todo el DOM (texto visible + atributos
    title/aria-label), donde también aparecen @ en mensajes del grupo."""
    found: set[str] = set()

    try:
        page.wait_for_selector('[data-testid="chat-subtitle"]', state="visible", timeout=5_000)
    except PlaywrightTimeoutError:
        pass

    subtitle = page.locator(
        '[data-testid="chat-subtitle"] [data-testid="selectable-text"], '
        '[data-testid="chat-subtitle"]'
    ).first
    try:
        title = subtitle.get_attribute("title", timeout=3_000)
        if title:
            found.update(handles(title))
    except Exception:
        pass

    try:
        text = page.evaluate(
            """() => {
                const parts = [document.body.innerText || ''];
                for (const el of document.querySelectorAll('[title], [aria-label]')) {
                    const t = el.getAttribute('title');
                    const a = el.getAttribute('aria-label');
                    if (t) parts.push(t);
                    if (a) parts.push(a);
                }
                return parts.join('\\n');
            }"""
        )
        found.update(handles(text))
    except Exception:
        pass

    return found


def write_csv(found: set[str]) -> None:
    with OUTPUT_FILE.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["arroba"])
        for handle in sorted(found, key=str.casefold):
            writer.writerow([handle])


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
                    found = active_group_handles(page)
                    break
                except RuntimeError as error:
                    print(f"\n{error}")
                    print("Espera a que WhatsApp Web cargue por completo y abre el grupo.")
            write_csv(found)
            print(f"\nListo: {len(found)} arrobas exportados.")
            print(f"Archivo: {OUTPUT_FILE}")
            input("Pulsa ENTER para cerrar el navegador... ")
        finally:
            context.close()


if __name__ == "__main__":
    main()