"""Exporta los identificadores @ visibles de los miembros del grupo abierto.

Abre primero el grupo en WhatsApp Web. El resultado se guarda en un CSV que
puede abrirse directamente con Excel.
"""

from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright


BASE_DIR = Path(__file__).resolve().parent
USER_DATA_DIR = BASE_DIR / "whatsapp_session"
OUTPUT_FILE = BASE_DIR / f"arrobas_grupo_{datetime.now():%Y%m%d_%H%M%S}.csv"
# Acepta letras, dígitos, punto, guion y guion bajo después de @.
HANDLE_PATTERN = re.compile(r"(?<![\w@])@([\w.-]{3,64})(?![\w.-])", re.UNICODE)


def handles(text: str) -> set[str]:
    return {f"@{match}" for match in HANDLE_PATTERN.findall(text or "")}


def active_group_handles(page) -> set[str]:
    """Abre cada ficha de participante para leer el @ que muestra WhatsApp."""
    try:
        page.locator('[data-testid="conversation-header"]').click(timeout=3_000)
    except PlaywrightTimeoutError as error:
        raise RuntimeError("Abre primero el grupo del que quieres extraer los @.") from error
    page.wait_for_timeout(500)

    drawer = page.locator('[data-testid="drawer-right"]').last
    if drawer.count() == 0:
        raise RuntimeError("No se pudo abrir la información del grupo.")

    # Encuentra el área que WhatsApp permite desplazar dentro del panel lateral.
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
    participant_list = scrollables.nth(scroll_index)

    found: set[str] = set()
    visited: set[str] = set()
    for _ in range(100):
        # En diferentes versiones, cada participante es listitem o cell-frame.
        rows = participant_list.locator('[role="listitem"], [data-testid="cell-frame-container"]')
        if rows.count() == 0:
            rows = drawer.locator('[role="listitem"], [data-testid="cell-frame-container"]')

        for index in range(rows.count()):
            row = rows.nth(index)
            try:
                label = (row.inner_text(timeout=800) or "").strip()
                # Elementos como «Añadir participantes» no son perfiles.
                if not label or label in visited or "Añadir participante" in label:
                    continue
                visited.add(label)
                row.click(timeout=1_200)
                page.wait_for_timeout(350)

                # La ficha de perfil reemplaza o abre otro panel a la derecha.
                profile = page.locator('[data-testid="drawer-right"]').last
                found.update(handles(profile.inner_text(timeout=1_200)))
                labels = profile.locator('[title], [aria-label]').evaluate_all(
                    """els => els.flatMap(e => [e.getAttribute('title') || '',
                                                 e.getAttribute('aria-label') || ''])"""
                )
                found.update(handles("\n".join(labels)))
                page.keyboard.press("Escape")
                page.wait_for_timeout(220)
            except PlaywrightTimeoutError:
                # Se omiten filas que no son un participante o se recargan al bajar.
                continue

        # Recupera el panel del grupo y carga el siguiente bloque de participantes.
        drawer = page.locator('[data-testid="drawer-right"]').last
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
        participant_list = scrollables.nth(scroll_index)
        before, after = participant_list.evaluate(
            """el => {
                const before = el.scrollTop;
                el.scrollTop += Math.max(350, el.clientHeight * .8);
                return [before, el.scrollTop];
            }"""
        )
        page.wait_for_timeout(250)
        if after == before:
            break

    page.keyboard.press("Escape")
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
            page = context.pages[0] if context.pages else context.new_page()
            page.goto("https://web.whatsapp.com", wait_until="domcontentloaded")
            input("Abre el grupo en WhatsApp Web y, cuando esté abierto, pulsa ENTER... ")
            found = active_group_handles(page)
            write_csv(found)
            print(f"\nListo: {len(found)} arrobas exportados.")
            print(f"Archivo: {OUTPUT_FILE}")
            input("Pulsa ENTER para cerrar el navegador... ")
        finally:
            context.close()


if __name__ == "__main__":
    main()
