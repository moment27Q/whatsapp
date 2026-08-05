from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

from extraer_arrobas import (
    BASE_DIR,
    USER_DATA_DIR,
    FULL_LIST_PATTERN,
    drawer_heading_text,
    expand_full_member_list,
    force_close_right_panel,
    get_drawer,
    is_showing_contact_profile,
    open_group_info,
    wait_for_whatsapp_ready,
)

OUTPUT = BASE_DIR / f"diagnostico_{datetime.now():%Y%m%d_%H%M%S}.txt"

VER_TODOS_JS = r"""
() => {
    const pattern = /ver\s+(todos|los\s+\d+)|see\s+all|view\s+all/i;
    const out = [];
    for (const el of document.querySelectorAll('*')) {
        const text = (el.textContent || '').replace(/\s+/g, ' ').trim();
        if (!pattern.test(text)) continue;
        if (el.children.length > 8) continue;
        const anc = [];
        let n = el.parentElement;
        for (let i = 0; i < 3 && n; i++, n = n.parentElement) {
            anc.push((n.tagName || '').toLowerCase()
                + ':testid=' + (n.getAttribute('data-testid') || '-')
                + ':role=' + (n.getAttribute('role') || '-'));
        }
        out.push({
            tag: el.tagName.toLowerCase(),
            testid: el.getAttribute('data-testid'),
            role: el.getAttribute('role'),
            cls: (el.className || '').toString().slice(0, 60),
            visible: el.getClientRects().length > 0,
            text: text.slice(0, 80),
            len: text.length,
            anc: anc,
        });
    }
    out.sort((a, b) => a.len - b.len);
    return out.slice(0, 12);
}
"""

TITLES_JS = r"""
() => {
    const out = [];
    for (const el of document.querySelectorAll('*')) {
        for (const attr of ['title', 'aria-label']) {
            const v = el.getAttribute(attr);
            if (!v || !v.includes('@')) continue;
            const anc = [];
            let n = el.parentElement;
            for (let i = 0; i < 3 && n; i++, n = n.parentElement) {
                anc.push((n.tagName || '').toLowerCase()
                    + ':testid=' + (n.getAttribute('data-testid') || '-')
                    + ':role=' + (n.getAttribute('role') || '-'));
            }
            out.push({
                attr: attr,
                tag: el.tagName.toLowerCase(),
                testid: el.getAttribute('data-testid'),
                role: el.getAttribute('role'),
                cls: (el.className || '').toString().slice(0, 60),
                len: v.length,
                value: v.slice(0, 400),
                anc: anc,
            });
        }
    }
    return out;
}
"""


def log(file, msg: str) -> None:
    print(msg)
    file.write(msg + "\n")


def is_expanded(page) -> bool:
    try:
        return page.locator('[data-testid="drawer-right"]').get_by_text(FULL_LIST_PATTERN).count() == 0
    except Exception:
        return False


def topmost_at(page, x, y):
    try:
        return page.evaluate(
            "([x, y]) => { const el = document.elementFromPoint(x, y); "
            "return el ? el.tagName + ':testid=' + (el.getAttribute('data-testid') || '-') "
            "+ ':role=' + (el.getAttribute('role') || '-') : 'null'; }",
            [x, y],
        )
    except Exception as error:
        return f"ERROR {error}"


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

                log(file, "== A) Candidatos 'Ver todos' ==")
                try:
                    log(file, json.dumps(page.evaluate(VER_TODOS_JS), ensure_ascii=False, indent=1))
                except Exception as error:
                    log(file, f"A: ERROR {error}")

                log(file, "\n== B) Clics en el botón 'Ver todos' ==")
                btn = page.locator('[data-testid="drawer-right"] [role="button"]').filter(
                    has_text=FULL_LIST_PATTERN
                )
                log(file, "botones con texto: " + str(btn.count()))
                for i in range(btn.count()):
                    el = btn.nth(i)
                    info = f"  btn[{i}]"
                    try:
                        info += f" visible={el.is_visible()}"
                    except Exception as error:
                        info += f" visible=ERR {error}"
                    try:
                        box = el.bounding_box()
                        info += f" box={box}"
                    except Exception as error:
                        info += f" box=ERR {error}"
                    log(file, info)
                    if box:
                        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
                        log(file, f"    elementFromPoint({int(cx)},{int(cy)}): {topmost_at(page, cx, cy)}")
                    if not el.is_visible():
                        continue
                    try:
                        el.click(timeout=2_000)
                        page.wait_for_timeout(1_200)
                        log(file, f"    click() OK -> expanded={is_expanded(page)}")
                    except Exception as error:
                        log(file, f"    click() ERROR {type(error).__name__}: {str(error)[:200]}")
                    if is_expanded(page):
                        break
                    try:
                        el.evaluate("el => el.click()")
                        page.wait_for_timeout(1_200)
                        log(file, f"    js click() -> expanded={is_expanded(page)}")
                    except Exception as error:
                        log(file, f"    js click ERROR {type(error).__name__}: {str(error)[:200]}")
                    if is_expanded(page):
                        break

                log(file, "\n== C) Después de intentar expandir ==")
                log(file, "heading: " + drawer_heading_text(page))
                log(file, "expanded: " + str(is_expanded(page)))
                drawer = get_drawer(page)
                try:
                    text = drawer.inner_text(timeout=2_000)
                    log(file, "panel text (primeros 2000):\n" + (text or "")[:2000])
                except Exception as error:
                    log(file, f"C text: ERROR {error}")
                try:
                    testids = page.locator(
                        '[data-testid="drawer-right"] [data-testid]'
                    ).evaluate_all(
                        "els => [...new Set(els.map(e => e.getAttribute('data-testid')))].join(', ')"
                    )
                    log(file, "testids drawer-right: " + testids)
                except Exception as error:
                    log(file, f"C testids: ERROR {error}")

                log(file, "\n== D) Contenedor scrollable dentro del panel ==")
                try:
                    scrollables = page.locator(
                        '[data-testid="drawer-right"], [data-testid="drawer-right"] *'
                    )
                    best = scrollables.evaluate_all(
                        """els => {
                            let b = null;
                            els.forEach((el, i) => {
                                const o = el.scrollHeight - el.clientHeight;
                                if (o > 5 && (!b || o > b.overflow)) {
                                    b = {i, overflow: o, h: el.scrollHeight, c: el.clientHeight,
                                         top: el.scrollTop, testid: el.getAttribute('data-testid') || '',
                                         role: el.getAttribute('role') || ''};
                                }
                            });
                            return b;
                        }"""
                    )
                    log(file, "mejor scrollable: " + json.dumps(best, ensure_ascii=False))
                    if best:
                        rows = scrollables.nth(best["i"]).locator(
                            '[role="listitem"], [data-testid="cell-frame-container"]'
                        )
                        log(file, "filas: " + str(rows.count()))
                        for i in range(min(rows.count(), 20)):
                            try:
                                log(file, f"  fila[{i}]: {rows.nth(i).inner_text(timeout=800)!r}")
                            except Exception as error:
                                log(file, f"  fila[{i}]: ERROR {error}")
                except Exception as error:
                    log(file, f"D: ERROR {error}")

                log(file, "\n== E) Elementos con title/aria-label que contienen @ ==")
                try:
                    log(file, json.dumps(page.evaluate(TITLES_JS), ensure_ascii=False, indent=1))
                except Exception as error:
                    log(file, f"E: ERROR {error}")

                log(file, "\n== F) @ en TODO el DOM ==")
                try:
                    arrobas = page.evaluate(
                        r"""() => {
                            const out = new Set();
                            const bodyText = document.body.innerText || '';
                            for (const m of bodyText.matchAll(/@[\w.-]{3,64}/g)) out.add(m[0]);
                            return [...out];
                        }"""
                    )
                    log(file, json.dumps(sorted(arrobas), ensure_ascii=False, indent=1))
                except Exception as error:
                    log(file, f"F: ERROR {error}")

                log(file, "\n== G) Estado y cierre ==")
                log(file, "es perfil (marcadores): " + str(is_showing_contact_profile(page)))
                force_close_right_panel(page)

            print("\nDiagnóstico guardado en:", OUTPUT)
            input("Pulsa ENTER para cerrar el navegador... ")
        finally:
            context.close()


if __name__ == "__main__":
    main()
