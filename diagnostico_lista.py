from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

from extraer_arrobas import (
    BASE_DIR,
    USER_DATA_DIR,
    chat_subtitle_titles,
    drawer_heading_text,
    wait_for_whatsapp_ready,
)
from main import phone_numbers

OUTPUT = BASE_DIR / f"diagnostico_lista_{datetime.now():%Y%m%d_%H%M%S}.txt"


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
            input("Cuando la lista de chats esté cargada, pulsa ENTER... ")

            with OUTPUT.open("w", encoding="utf-8") as file:
                rows = page.locator('[data-testid="chat-list"] [data-testid="cell-frame-container"]')
                log(file, "filas de chat: " + str(rows.count()))

                log(file, "\n== 1) Abrir primera fila ==")
                try:
                    rows.nth(0).click(timeout=2_000)
                    page.wait_for_timeout(1_500)
                    log(file, "click fila[0] OK")
                except Exception as error:
                    log(file, f"click fila[0] ERROR {type(error).__name__}: {str(error)[:150]}")

                try:
                    title = page.locator('[data-testid="conversation-info-header-chat-title"]').first.inner_text(timeout=2_000)
                    log(file, "chat: " + repr(title))
                except Exception as error:
                    log(file, "title ERROR: " + str(error)[:120])

                log(file, "\n== 2) Abrir info del grupo (click en la cabecera) ==")
                for attempt in range(3):
                    try:
                        hdr = page.locator('[data-testid="conversation-header"]').first
                        log(file, f"intento {attempt}: header count={hdr.count()}")
                        hdr.click(timeout=3_000)
                        page.wait_for_timeout(1_000)
                        break
                    except Exception as error:
                        log(file, f"intento {attempt} click ERROR {type(error).__name__}: {str(error)[:120]}")
                        page.wait_for_timeout(400)

                drawer = page.locator('[data-testid="drawer-right"]')
                log(file, "drawer count: " + str(drawer.count()))
                if drawer.count() > 0:
                    log(file, "heading: " + drawer_heading_text(page))
                    log(file, "\n== 3) Tooltip del subtítulo con el drawer abierto ==")
                    text = chat_subtitle_titles(page)
                    log(file, "tooltip (primeros 600):\n" + repr(text[:600]))
                    log(file, "números del tooltip: " + json.dumps(sorted(phone_numbers(text)), ensure_ascii=False))

                    dt = drawer.first.inner_text(timeout=3_000)
                    log(file, "\n== 4) Texto del drawer (primeros 1800) ==")
                    log(file, (dt or "")[:1800])
                    log(file, "números del drawer: " + json.dumps(sorted(phone_numbers(dt)), ensure_ascii=False))

                    log(file, "\n== 5) Botón 'Ver todos' ==")
                    vt = page.locator('[data-testid="drawer-right"] [role="button"]').filter(has_text="Ver todos")
                    log(file, "ver todos count: " + str(vt.count()))
                    if vt.count() > 0:
                        for i in range(vt.count()):
                            try:
                                log(file, f"  vt[{i}] box={vt.nth(i).bounding_box()} visible={vt.nth(i).is_visible()}")
                            except Exception as error:
                                log(file, f"  vt[{i}] INFO ERROR: {str(error)[:100]}")

                        log(file, "\n== 6) Scroll del drawer hasta 'Ver todos' ==")
                        scrollables = page.locator(
                            '[data-testid="drawer-right"], [data-testid="drawer-right"] *'
                        )
                        best = scrollables.evaluate_all(
                            """els => {
                                let best = 0, bestOverflow = -1;
                                els.forEach((el, i) => {
                                    const o = el.scrollHeight - el.clientHeight;
                                    if (o > bestOverflow) [best, bestOverflow] = [i, o];
                                });
                                return best;
                            }"""
                        )
                        container = scrollables.nth(best)
                        for step in range(12):
                            try:
                                before, after = container.evaluate(
                                    """el => {
                                        const before = el.scrollTop;
                                        el.scrollTop += Math.max(350, el.clientHeight * .8);
                                        return [before, el.scrollTop];
                                    }"""
                                )
                                page.wait_for_timeout(250)
                            except Exception as error:
                                log(file, f"  scroll[{step}] ERROR: {str(error)[:100]}")
                                break
                            if step % 3 == 0 or vt.first.is_visible():
                                log(file, f"  scroll[{step}] {before}->{after} vt_visible={vt.first.is_visible()}")
                            if vt.first.is_visible():
                                break

                        log(file, "vt visible tras scroll: " + str(vt.first.is_visible()))
                        try:
                            vt.first.click(timeout=2_000)
                            page.wait_for_timeout(1_500)
                            log(file, "click Ver todos OK")
                        except Exception as error:
                            log(file, f"click Ver todos ERROR {type(error).__name__}: {str(error)[:150]}")

                        log(file, "\n== 7) Después de Ver todos ==")
                        log(file, "heading: " + drawer_heading_text(page))
                        try:
                            dt2 = drawer.first.inner_text(timeout=3_000)
                            log(file, "drawer text (primeros 1800):\n" + (dt2 or "")[:1800])
                            log(file, "números tras Ver todos: " + json.dumps(
                                sorted(phone_numbers(dt2)), ensure_ascii=False
                            ))
                        except Exception as error:
                            log(file, f"post Ver todos ERROR: {str(error)[:150]}")
                        log(file, "cell-frame-container en drawer: " + str(
                            drawer.locator('[data-testid="cell-frame-container"]').count()
                        ))

                log(file, "\n== 8) Cerrar paneles (Escape) ==")
                for _ in range(4):
                    if page.locator('[data-testid="drawer-right"]').count() == 0:
                        break
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(300)
                log(file, "drawer final: " + str(page.locator('[data-testid="drawer-right"]').count()))

            print("\nDiagnóstico guardado en:", OUTPUT)
            input("Pulsa ENTER para cerrar el navegador... ")
        finally:
            context.close()


if __name__ == "__main__":
    main()
