from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

from extraer_arrobas import (
    BASE_DIR,
    USER_DATA_DIR,
    drawer_heading_text,
    expand_full_member_list,
    force_close_right_panel,
    get_drawer,
    get_scrollable_participant_list,
    is_showing_contact_profile,
    open_group_info,
    wait_for_whatsapp_ready,
)

OUTPUT = BASE_DIR / f"diagnostico_{datetime.now():%Y%m%d_%H%M%S}.txt"


def log(file, msg: str) -> None:
    print(msg)
    file.write(msg + "\n")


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
            input("Abre el grupo y, cuando esté abierto, pulsa ENTER... ")

            with OUTPUT.open("w", encoding="utf-8") as file:
                open_group_info(page)
                expand_full_member_list(page)

                log(file, "== Panel de grupo / lista de miembros ==")
                log(file, "heading: " + drawer_heading_text(page))
                try:
                    testids = page.locator(
                        '[data-testid="drawer-right"] [data-testid]'
                    ).evaluate_all(
                        "els => [...new Set(els.map(e => e.getAttribute('data-testid')))].join(', ')"
                    )
                    log(file, "testids drawer: " + testids)
                except Exception as error:
                    log(file, f"testids: ERROR {error}")

                drawer = get_drawer(page)
                try:
                    log(file, "drawer text (primeros 2500):\n" + (drawer.inner_text(timeout=2_000) or "")[:2500])
                except Exception as error:
                    log(file, f"drawer text: ERROR {error}")

                participant_list = get_scrollable_participant_list(page)
                try:
                    info = participant_list.evaluate(
                        "el => ({h: el.scrollHeight, c: el.clientHeight, top: el.scrollTop})"
                    )
                    log(file, "contenedor scroll: " + json.dumps(info))
                except Exception as error:
                    log(file, f"scroll info: ERROR {error}")

                rows = participant_list.locator(
                    '[role="listitem"], [data-testid="cell-frame-container"]'
                )
                log(file, "filas en el contenedor: " + str(rows.count()))
                for i in range(min(rows.count(), 12)):
                    try:
                        log(file, f"  fila[{i}]: {rows.nth(i).inner_text(timeout=800)!r}")
                    except Exception as error:
                        log(file, f"  fila[{i}]: ERROR {error}")

                # Prueba de scroll: avanzar varias veces y ver si cambia.
                for step in range(5):
                    try:
                        before, after = participant_list.evaluate(
                            """el => {
                                const before = el.scrollTop;
                                el.scrollTop += Math.max(250, el.clientHeight * .7);
                                return [before, el.scrollTop];
                            }"""
                        )
                        page.wait_for_timeout(400)
                        log(file, f"  scroll[{step}]: {before} -> {after}")
                        if after == before:
                            break
                    except Exception as error:
                        log(file, f"  scroll[{step}]: ERROR {error}")
                        break

                # Abrir el primer miembro para ver la estructura del perfil.
                log(file, "\n== Perfil del primer miembro ==")
                clicked = False
                for i in range(min(rows.count(), 12)):
                    try:
                        rows.nth(i).click(timeout=1_200)
                        page.wait_for_timeout(600)
                        clicked = True
                        log(file, "filas después del click: " + str(
                            page.locator('[role="listitem"], [data-testid="cell-frame-container"]').count()
                        ))
                        break
                    except Exception as error:
                        log(file, f"  click fila[{i}]: ERROR {error}")

                if clicked:
                    log(file, "heading: " + drawer_heading_text(page))
                    log(file, "es perfil (marcadores): " + str(is_showing_contact_profile(page)))
                    try:
                        testids = page.locator(
                            '[data-testid="drawer-right"] [data-testid]'
                        ).evaluate_all(
                            "els => [...new Set(els.map(e => e.getAttribute('data-testid')))].join(', ')"
                        )
                        log(file, "testids drawer: " + testids)
                    except Exception as error:
                        log(file, f"testids: ERROR {error}")
                    try:
                        text = page.locator('[data-testid="drawer-right"]').last.inner_text(timeout=2_000)
                        log(file, "perfil text:\n" + (text or "")[:2500])
                    except Exception as error:
                        log(file, f"perfil text: ERROR {error}")
                    back = page.locator(
                        '[data-testid="drawer-right"] [aria-label="Atrás"], '
                        '[data-testid="drawer-right"] [aria-label="Back"], '
                        '[data-testid="drawer-right"] [data-testid="back"]'
                    )
                    log(file, "botones atrás visibles: " + str(back.count()))
                    force_close_right_panel(page)

            print("\nDiagnóstico guardado en:", OUTPUT)
            input("Pulsa ENTER para cerrar el navegador... ")
        finally:
            context.close()


if __name__ == "__main__":
    main()
