"""Prueba de punta a punta de la interfaz con un navegador real (Playwright + Chrome).

Uso:  python tests/e2e/prueba_interfaz.py [URL]   (por defecto levanta app.py en un puerto libre)
Recorre todos los botones visibles; imprime PASS/FAIL y termina con código 1 si algo falla.
Sin URL, levanta un servidor con una copia del TS4 y proyectos en una carpeta temporal.
Si se pasa una URL, tiene que ser la de un servidor de pruebas.
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
PDFS = sorted((ROOT / "tests" / "unifilares").glob("*.pdf"))
CHROME = next((c for c in (
    "/usr/bin/google-chrome", "/usr/bin/chromium",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
) if Path(c).exists()), None)
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def chip(pg):
    return pg.inner_text("#normaChip")


def chip_ok(pg):
    return "error" not in chip(pg)


def wait_idle(pg, ms=2500):
    pg.wait_for_timeout(ms)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    url = sys.argv[1] if len(sys.argv) > 1 else None
    server = None
    workspace = None
    if not url:
        workspace = tempfile.TemporaryDirectory(prefix="abb-e2e-")
        project_dir = Path(workspace.name) / "proyectos"
        project_dir.mkdir()
        fixture = project_dir / "ts4.json"
        fixture.write_bytes((ROOT / "datos" / "ts4_topografia.json").read_bytes())
        port = "8797"
        env = {**os.environ, "ABB_EDITOR_PORT": port, "ABB_PROJECTS_DIR": str(project_dir),
               "ABB_FORMATS_DIR": str(Path(workspace.name) / "formatos"),
               "ABB_PRICES_FILE": str(Path(workspace.name) / "precios.json")}
        start = "import proyectos, runpy; proyectos.LEGACY['ts4'] = proyectos.PROJECTS_DIR / 'ts4.json'; runpy.run_module('app', run_name='__main__')"
        server = subprocess.Popen([sys.executable, "-c", start], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        time.sleep(2)
        url = f"http://127.0.0.1:{port}"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"]) if CHROME else p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
            pg = ctx.new_page()
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.on("dialog", lambda d: d.accept("Copia prueba") if d.type == "prompt" else d.accept())

            # 1) Abrir el TS4 guardado: debe quedar dentro de normativa sin tocar nada.
            pg.goto(url + "/?id=ts4#editor")
            wait_idle(pg, 5000)
            check("abrir TS4: sin errores de normativa", chip_ok(pg), chip(pg))
            check("abrir TS4: lista de circuitos", pg.locator("#deviceList .item").count() >= 10)
            check("abrir TS4: sin botones viejos", pg.locator("#normaComplete, #normaCheck, #apply, #save").count() == 0)
            wait_idle(pg, 3000); pg.reload(); wait_idle(pg, 5000)
            check("reabrir TS4: no se vuelve a rearmar", "rearmado" not in pg.inner_text("#message"), pg.inner_text("#message")[:60])
            check("reabrir TS4: sin errores", chip_ok(pg) and pg.evaluate("validationResult.errors") == 0, chip(pg))

            # 2) Zoom.
            vb = pg.get_attribute("#board", "viewBox")
            pg.click("#zoomIn")
            check("zoom +", pg.get_attribute("#board", "viewBox") != vb)
            pg.click("#zoomOut"); pg.click("#focus"); pg.click("#fit")
            check("zoom: ver todo", pg.get_attribute("#board", "viewBox") is not None)

            # 3) Seleccionar y renombrar circuito.
            pg.click("#deviceList .item >> nth=0")
            check("seleccionar: tarjeta visible", pg.is_visible("#editor"))
            pg.fill("#circuit", "PRUEBA-1"); pg.press("#circuit", "Tab"); wait_idle(pg, 600)
            check("renombrar circuito", "PRUEBA-1" in pg.inner_text("#deviceList"))

            # 4) Deshacer / rehacer.
            pg.click("#undo"); wait_idle(pg, 400)
            check("deshacer", "PRUEBA-1" not in pg.inner_text("#deviceList"))
            pg.click("#redo"); wait_idle(pg, 400)
            check("rehacer", "PRUEBA-1" in pg.inner_text("#deviceList"))
            pg.keyboard.press("Control+z"); wait_idle(pg, 400)
            check("Ctrl+Z", "PRUEBA-1" not in pg.inner_text("#deviceList"))

            # 5) Arrastrar un equipo.
            q = pg.evaluate("project.devices.findIndex(d=>d.tag==='QS1')")  # QS1 está solo en su fila: hay lugar a los costados
            box = pg.locator(f"#board .device[data-index='{q}']").bounding_box()
            x0 = pg.evaluate(f"project.devices[{q}].x")
            pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            pg.mouse.down(); pg.mouse.move(box["x"] + box["width"] / 2 + 25, box["y"] + box["height"] / 2, steps=6); pg.mouse.up()
            wait_idle(pg, 1500)
            check("arrastrar equipo a lugar libre", pg.evaluate(f"project.devices[{q}].x") != x0)
            pg.keyboard.press("Control+z"); wait_idle(pg, 1500)
            # Soltarlo encima de otro: vuelve a su lugar y avisa.
            a, b = pg.evaluate("[0,1].map(k=>project.devices.filter(d=>d.tag.startsWith('QF')&&!isDin(d))[k].tag)")
            ia, ib = (pg.evaluate(f"project.devices.findIndex(d=>d.tag==='{t}')") for t in (a, b))
            ba, bb = (pg.locator(f"#board .device[data-index='{k}']").bounding_box() for k in (ia, ib))
            xa = pg.evaluate(f"project.devices[{ia}].x")
            pg.mouse.move(ba["x"] + ba["width"] / 2, ba["y"] + ba["height"] / 2)
            pg.mouse.down(); pg.mouse.move(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2, steps=8); pg.mouse.up()
            wait_idle(pg, 800)
            check("soltar encima de otro: vuelve y avisa", pg.evaluate(f"project.devices[{ia}].x") == xa and "No hay lugar" in pg.inner_text("#message"))
            pg.keyboard.press("Control+z"); wait_idle(pg, 1500)
            # Equipo DIN (riel inferior): al soltarlo debe quedar en su riel, no saltar al primero.
            i = pg.evaluate("project.devices.findIndex(d=>isDin(d))")
            y0 = pg.evaluate(f"project.devices[{i}].y")
            box = pg.locator(f"#board .device[data-index='{i}']").bounding_box()
            pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            pg.mouse.down(); pg.mouse.move(box["x"] + box["width"] / 2 + 40, box["y"] + box["height"] / 2 + 3, steps=6); pg.mouse.up()
            wait_idle(pg, 2000)
            check("arrastrar DIN: queda en su riel", abs(pg.evaluate(f"project.devices[{i}].y") - y0) < 1, f"{y0} -> {pg.evaluate(f'project.devices[{i}].y')}")
            check("arrastrar DIN: sin errores geométricos", pg.evaluate("validationResult.errors") == 0, str(pg.evaluate("validationResult.findings.map(f=>f.message)"))[:120])
            pg.keyboard.press("Control+z"); wait_idle(pg, 1500)

            # 6) Agregar equipo.
            n = pg.evaluate("project.devices.length")
            pg.click("#showAdd")
            check("agregar: abre ventana", pg.is_visible("#addPanel"))
            pg.fill("#newCircuit", "NUEVO-1"); pg.click("#add"); wait_idle(pg, 4000)
            check("agregar: equipo sumado", pg.evaluate("project.devices.length") == n + 1)
            check("agregar: aparece en la lista", "NUEVO-1" in pg.inner_text("#deviceList"))
            check("agregar: sigue dentro de normativa", chip_ok(pg), chip(pg))
            pg.click("#showAdd"); pg.click("#addCancel")
            check("agregar: cancelar cierra", not pg.is_visible("#addPanel"))

            # 6b) Fluidez: valores propuestos, duplicar, Escape, clic en vacío, Supr, reordenar en el riel, tooltip.
            pg.click("#showAdd")
            check("agregar: propone el equipo más usado", pg.input_value("#shell") == pg.evaluate("usualShell()"))
            check("agregar: propone el siguiente circuito", pg.input_value("#newCircuit") == pg.evaluate("nextCircuit()") != "", pg.input_value("#newCircuit"))
            pg.click("#addCancel")
            pg.click("#deviceList .item >> nth=0"); k = pg.evaluate("project.devices.length")
            pg.click("#duplicate"); wait_idle(pg, 4000)
            check("duplicar equipo", pg.evaluate("project.devices.length") == k + 1 and pg.is_visible("#editor"))
            dup = pg.evaluate("project.devices[selected].tag")
            check("tooltip en el equipo", pg.evaluate("!!document.querySelector('#board .device title')"))
            pg.evaluate("document.activeElement.blur()"); pg.keyboard.press("Delete"); wait_idle(pg, 1500)
            check("Supr borra el equipo", pg.evaluate("project.devices.length") == k and not pg.evaluate(f"project.devices.some(d=>d.tag==='{dup}')"))
            pg.click("#deviceList .item >> nth=0"); pg.evaluate("document.activeElement.blur()"); pg.keyboard.press("Escape"); wait_idle(pg, 300)
            check("Escape quita la selección", pg.evaluate("selected===null") and not pg.is_visible("#editor"))
            pg.click("#deviceList .item >> nth=0"); bb = pg.locator("#board").bounding_box()
            pg.mouse.click(bb["x"] + 12, bb["y"] + bb["height"] - 12); wait_idle(pg, 300)
            check("clic en el vacío quita la selección", pg.evaluate("selected===null"))
            # reordenar: dos equipos DIN contiguos del mismo riel
            pair = pg.evaluate("""(()=>{const din=project.devices.filter(isDin);for(const a of din)for(const b of din)if(a!==b&&Math.abs(a.y-b.y)<1&&Math.abs(a.x+a.w-b.x)<1)return [a.tag,b.tag];return null})()""")
            if pair:
                ia, ib = (pg.evaluate(f"project.devices.findIndex(d=>d.tag==='{t}')") for t in pair)
                ba, bb2 = (pg.locator(f"#board .device[data-index='{i}']").bounding_box() for i in (ia, ib))
                pg.mouse.move(ba["x"] + ba["width"] / 2, ba["y"] + ba["height"] / 2); pg.mouse.down()
                pg.mouse.move(bb2["x"] + bb2["width"] * .8, bb2["y"] + bb2["height"] / 2, steps=8); pg.mouse.up(); wait_idle(pg, 1500)
                xa, xb = (pg.evaluate(f"project.devices.find(d=>d.tag==='{t}').x") for t in pair)
                check("reordenar en el riel (soltar sobre otro)", xa > xb and "movido" in pg.inner_text("#message"), f"{pair} {xa} {xb}")
                check("reordenar: sin superposiciones", pg.evaluate("validationResult.errors") == 0)
                pg.keyboard.press("Control+z"); wait_idle(pg, 1500)
            else:
                check("reordenar en el riel: hay dos DIN contiguos", False)

            # 7) Eliminar equipo.
            pg.click("#deviceList .item:has-text('NUEVO-1')"); pg.click("#remove"); wait_idle(pg, 1500)
            check("eliminar equipo", pg.evaluate("project.devices.length") == n)

            # 7-cat) Catálogo ABB filtrable (Polos, Calibre, Cortocircuito) + arrastre al tablero + popup nombre de circuito.
            pg.click("#tabCatalog"); wait_idle(pg, 300)
            check("catálogo: abre pestaña con filtros", pg.is_visible("#catalogPane") and pg.locator("#catalogList .cat-item").count() >= 50)
            pg.select_option("#catPoles", "3"); pg.select_option("#catIn", "16"); pg.select_option("#catKa", "10"); wait_idle(pg, 200)
            cards_txt = pg.inner_text("#catalogList")
            check("catálogo: filtra por polos, calibre y cortocircuito (3P / 16 A / 10 kA)", "S203M-C16" in cards_txt and pg.locator("#catalogList .cat-item").count() <= 5, cards_txt[:80])
            cbox_item = pg.locator("#catalogList .cat-item").first.bounding_box()
            bbox_svg = pg.locator("#board").bounding_box()
            pg.mouse.move(cbox_item["x"] + 25, cbox_item["y"] + cbox_item["height"] / 2)
            pg.mouse.down()
            pg.mouse.move(bbox_svg["x"] + bbox_svg["width"] * 0.5, bbox_svg["y"] + bbox_svg["height"] * 0.55, steps=10)
            check("catálogo: fantasma 1:1 visible sobre el tablero", pg.locator("#catGhost").count() == 1)
            pg.mouse.up(); wait_idle(pg, 300)
            check("catálogo: al soltar despliega ventana de nombre de circuito", pg.is_visible("#dropCircuitPanel"))
            pg.fill("#dropCircuit", "ARRASTRE-1"); pg.fill("#dropDesc", "Prueba arrastre")
            pg.click("#dropConfirm"); wait_idle(pg, 3500)
            dropped = pg.evaluate("project.devices.find(d=>d.circuit==='ARRASTRE-1')")
            check("catálogo: equipo arrastrado agregado con código ABB verificado", bool(dropped) and dropped.get("model") == "S203M-C16" and dropped.get("orderCode") == "2CDS273001R0164", str(dropped and (dropped.get("model"), dropped.get("orderCode"))))
            check("catálogo: equipo arrastrado sin errores geométricos", pg.evaluate("validationResult.errors") == 0, chip(pg))
            pg.evaluate("document.activeElement.blur()"); pg.keyboard.press("Control+z"); wait_idle(pg, 1200)
            check("catálogo: Ctrl+Z deshace el equipo arrastrado", pg.evaluate("project.devices.length") == n)
            pg.click("#catClear"); pg.click("#tabCircuits"); wait_idle(pg, 200)
            # Filtros también dentro de la ventana «＋ Agregar equipo»
            pg.click("#showAdd"); wait_idle(pg, 200)
            pg.select_option("#addPoles", "4"); pg.select_option("#addIn", "80"); pg.select_option("#addKa", "25"); wait_idle(pg, 200)
            check("agregar: filtros en ventana encuentran XT1C 80 A 25 kA", "XT1C" in pg.inner_text("#addCatalogList"))
            pg.click("#addCatalogList .cat-item >> nth=0"); wait_idle(pg, 150)
            check("agregar: elegir del filtro completa carcasa y modelo", "XT1C" in pg.input_value("#newModel"))
            pg.click("#addCancel")

            # 7a) Canaletas automáticas: verticales + horizontales; estirar desde un extremo (convierte a manual).
            check("canaletas automáticas: hay verticales", pg.evaluate("project.accessories.filter(a=>a.type==='wiring_duct'&&a.orientation==='v').length") >= 1)
            hi = pg.evaluate("project.accessories.findIndex(a=>a.type==='wiring_duct'&&a.orientation==='h'&&a.auto)")
            grip = pg.locator(f"#board .duct[data-auto='{hi}'] .grip[data-end='end']").bounding_box()
            w0 = pg.evaluate(f"project.accessories[{hi}].w"); x_start = pg.evaluate(f"project.accessories[{hi}].x")
            pg.mouse.move(grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2); pg.mouse.down()
            pg.mouse.move(grip["x"] - 60, grip["y"] + grip["height"] / 2, steps=6); pg.mouse.up(); wait_idle(pg, 800)
            d = pg.evaluate("(a=>a&&{w:a.w,x:a.x,manual:a.manual})(ductById(selDuct))")
            check("estirar canaleta desde el extremo derecho (acortar)", d and d["manual"] and d["w"] < w0 and d["x"] == x_start and d["w"] % 5 == 0, str(d))
            check("tocar una automática pasa todas a manual", pg.evaluate("project.ductMode") == "manual")
            id_ = pg.evaluate("selDuct"); grip = pg.locator(f"#board .duct[data-duct='{id_}'] .grip[data-end='start']").bounding_box()
            pg.mouse.move(grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2); pg.mouse.down()
            pg.mouse.move(grip["x"] + 40, grip["y"] + grip["height"] / 2, steps=6); pg.mouse.up(); wait_idle(pg, 800)
            d2 = pg.evaluate("(a=>({w:a.w,x:a.x}))(ductById(selDuct))")
            check("estirar desde el extremo izquierdo mueve el inicio", d2["x"] > d["x"] and abs((d2["x"] + d2["w"]) - (d["x"] + d["w"])) < 0.01, str(d2))
            vi = pg.evaluate("project.accessories.findIndex(a=>a.type==='wiring_duct'&&a.orientation==='v')")
            vid = pg.evaluate(f"project.accessories[{vi}].id"); grip = pg.locator(f"#board .duct[data-duct='{vid}'] .grip[data-end='end']").bounding_box()
            h0 = pg.evaluate(f"project.accessories[{vi}].h")
            pg.mouse.move(grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2); pg.mouse.down()
            pg.mouse.move(grip["x"] + grip["width"] / 2, grip["y"] + 80, steps=6); pg.mouse.up(); wait_idle(pg, 800)
            check("estirar canaleta vertical desde arriba", pg.evaluate(f"ductById('{vid}').h") < h0)
            pg.keyboard.press("Control+z"); pg.keyboard.press("Control+z"); pg.keyboard.press("Control+z"); pg.keyboard.press("Control+z"); wait_idle(pg, 1500)
            check("deshacer vuelve a canaletas automáticas", pg.evaluate("project.ductMode") != "manual", str(pg.evaluate("project.ductMode")))

            # 7b) Canaletas a mano.
            autos = pg.evaluate("project.accessories.filter(a=>a.type==='wiring_duct').length")
            pg.click("#showDuct")
            check("canaleta: abre ventana", pg.is_visible("#ductPanel"))
            pg.select_option("#newDuctOri", "v"); pg.fill("#newDuctLen", "600")
            sec = pg.evaluate("ducts.sections.findIndex(x=>x.widthMm===40&&x.heightMm===60)")
            pg.select_option("#newDuctSec", str(sec)); pg.click("#ductForm button[type=submit]"); wait_idle(pg, 1500)
            nd = pg.evaluate("project.accessories.filter(a=>a.type==='wiring_duct'&&a.manual).length")
            check("canaleta: automáticas pasan a editables", pg.evaluate("project.ductMode") == "manual" and nd == autos + 1, f"{autos}->{nd}")
            check("canaleta: vertical 40x600", pg.evaluate("(a=>[a.orientation,a.w,a.h])(ductById(selDuct))") == ["v", 40, 600])
            check("canaleta: tarjeta visible", pg.is_visible("#ductCard"))
            check("canaleta: no pisa equipos", pg.evaluate("!ductHits(ductById(selDuct))"))
            wait_idle(pg, 1500)
            check("canaleta: código ABB asignado", (pg.evaluate("ductById(selDuct).orderCode") or "").startswith("1SL9"), pg.evaluate("ductById(selDuct).orderCode"))
            x0 = pg.evaluate("ductById(selDuct).x")
            pg.evaluate("document.activeElement.blur()")
            pg.keyboard.press("ArrowRight"); wait_idle(pg, 300)
            check("canaleta: flecha mueve 5 mm", pg.evaluate("ductById(selDuct)?.x") == x0 + 5 or "No hay lugar" in pg.inner_text("#message"), str(pg.evaluate("ductById(selDuct)?.x")))
            pg.fill("#ductLen", "450"); pg.press("#ductLen", "Tab"); wait_idle(pg, 400)
            check("canaleta: cambiar largo", pg.evaluate("ductById(selDuct).h") == 450)
            pg.select_option("#ductSec", str(pg.evaluate("ducts.sections.findIndex(x=>x.widthMm===25&&x.heightMm===40)"))); wait_idle(pg, 400)
            check("canaleta: cambiar sección", pg.evaluate("(a=>[a.w,a.sectionMm,a.depthMm])(ductById(selDuct))") == [25, 25, 40])
            id_ = pg.evaluate("selDuct")
            duct = pg.locator(f"#board .duct[data-duct='{id_}']")
            duct.wait_for(state="visible", timeout=10000)  # tras cambiar la sección el tablero se vuelve a dibujar
            box = duct.bounding_box()
            y0 = pg.evaluate("ductById(selDuct).y")
            pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            pg.mouse.down(); pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2 - 20, steps=5); pg.mouse.up(); wait_idle(pg, 500)
            moved = pg.evaluate("ductById(selDuct).y")
            check("canaleta: arrastrar", moved != y0 or "No hay lugar" in pg.inner_text("#message"), f"{y0}->{moved}")
            check("canaleta: posición en múltiplos de 5 mm", moved % 5 == 0)
            # soltarla sobre un equipo: vuelve
            dev = pg.locator("#board .device >> nth=0").bounding_box()
            box = pg.locator(f"#board .duct[data-duct='{id_}']").bounding_box()
            prev_pos = pg.evaluate("(a=>[a.x,a.y])(ductById(selDuct))")
            pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            pg.mouse.down(); pg.mouse.move(dev["x"] + dev["width"] / 2, dev["y"] + dev["height"] / 2, steps=8); pg.mouse.up(); wait_idle(pg, 500)
            check("canaleta: sobre un equipo vuelve a su lugar", pg.evaluate("(a=>[a.x,a.y])(ductById(selDuct))") == prev_pos)
            pg.click("#ductRotate"); wait_idle(pg, 400)
            rot = pg.evaluate("(a=>[a.orientation,a.w,a.h])(ductById(selDuct))")
            check("canaleta: girar", rot == ["h", 450, 25] or "No entra" in pg.inner_text("#message"), str(rot))
            wait_idle(pg, 1500)
            check("canaleta: dentro de normativa", chip_ok(pg), chip(pg))
            pg.click("#ductRemove"); wait_idle(pg, 500)
            check("canaleta: eliminar", pg.evaluate("project.accessories.filter(a=>a.type==='wiring_duct'&&a.manual).length") == autos)
            pg.click("#moreBtn")
            check("menú: volver a automáticas visible", pg.is_visible("#autoDucts"))
            pg.click("#autoDucts"); wait_idle(pg, 2000)
            check("volver a canaletas automáticas", pg.evaluate("project.ductMode") == "auto" and pg.evaluate("project.accessories.filter(a=>a.type==='wiring_duct'&&a.auto).length") == autos)

            # 8) Chip y menú.
            pg.click("#normaChip")
            check("chip: muestra detalle", pg.is_visible("#normaPanel") and len(pg.inner_text("#normaPanel")) > 5)
            pg.click("#board", position={"x": 10, "y": 10})
            check("chip: se cierra al hacer clic afuera", not pg.is_visible("#normaPanel"))
            pg.click("#moreBtn")
            check("menú ⋯ abre", pg.is_visible("#moreMenu"))
            pg.click("#autoFree"); wait_idle(pg, 4000)
            check("rearmar con riel libre", chip_ok(pg), chip(pg))
            pg.click("#moreBtn"); pg.click("#autoLayout"); wait_idle(pg, 4000)
            check("rearmar", chip_ok(pg), chip(pg))
            # Reserva de espacio (pedido 2026-11-23): se pide 20 %, se rearma y el libre real queda informado y ≥ 20 %.
            pg.click("#moreBtn"); pg.fill("#reservePct", "20"); pg.press("#reservePct", "Enter"); pg.dispatch_event("#reservePct", "change"); wait_idle(pg, 5000)
            info = pg.inner_text("#reserveInfo") if pg.is_visible("#moreMenu") else (pg.click("#moreBtn") or pg.inner_text("#reserveInfo"))
            libre = float(info.split("Libre hoy: ")[1].split(" %")[0].replace(",", ".")) if "Libre hoy" in info else -1
            check("reserva 20 %: se rearma, queda ≥ 20 % libre y se informa", libre >= 20 and chip_ok(pg) and pg.evaluate("project.reservePercent") == 20, info)
            pg.keyboard.press("Escape")
            if pg.is_visible("#moreMenu"):
                pg.click("#moreBtn")
            pg.click("#moreBtn")
            with pg.expect_download() as dl:
                pg.click("#exportJson")
            check("guardar copia JSON", Path(dl.value.path()).stat().st_size > 1000)
            check("menú se cierra al elegir una opción", not pg.is_visible("#moreMenu"))
            pg.click("#moreBtn")
            options = pg.eval_on_selector_all("#enclosure option", "o=>o.map(x=>x.value)")
            prev = pg.evaluate("project.enclosure.id")
            spill = pg.evaluate("""[...document.querySelectorAll('#board .device')].flatMap(g=>{const hb=g.querySelector('.hitbox');if(!hb)return [];const r=hb.getBoundingClientRect();
              return [...g.querySelectorAll('text')].filter(t=>t.getAttribute('fill')!=='#1c1c1c'&&t.textContent.trim()).filter(t=>{const b=t.getBoundingClientRect();return b.width>0&&(b.left<r.left-1||b.right>r.right+1)}).map(t=>t.textContent)}).slice(0,5)""")
            check("ningún texto impreso sale del ancho de su equipo", not spill, str(spill))
            small = pg.evaluate("[...catalog.enclosures].sort((a,b)=>a.externalBody.width*a.externalBody.height-b.externalBody.width*b.externalBody.height)[0].id")
            pg.select_option("#enclosure", small); wait_idle(pg, 3000)
            check("gabinete chico donde no entra: se mantiene el anterior", pg.evaluate("project.enclosure.id") == prev and pg.input_value("#enclosure") == prev)
            big = pg.evaluate("[...catalog.enclosures].sort((a,b)=>b.externalBody.width*b.externalBody.height-a.externalBody.width*a.externalBody.height)[0].id")
            pg.click("#moreBtn"); pg.select_option("#enclosure", big); wait_idle(pg, 4000)
            check("cambiar a gabinete grande", pg.evaluate("project.enclosure.id") == big)
            check("cambiar gabinete: dentro de normativa", chip_ok(pg) and pg.evaluate("validationResult.errors") == 0, chip(pg))
            # Testigos de tensión en la tapa (botón directo + menú ⋯) con sus portafusibles/fusibles en el riel.
            check("testigos: botón visible en la barra del lienzo", pg.is_visible("#signalsBtn"))
            pg.click("#signalsBtn"); wait_idle(pg, 200)
            check("testigos: selector despliega opciones 3F/1F/Sin", pg.is_visible("#signalsPop") and pg.locator("#signalsPop .sig-opt").count() == 3)
            pg.click("#signalsPop .sig-opt[data-sig='none']"); wait_idle(pg, 2000)
            check("testigos: quitar desde botón elimina luces y fusibles", not pg.evaluate("!!(project.signals&&project.signals.pilotLights&&project.signals.pilotLights.length)") and not pg.evaluate("project.accessories.some(a=>a.type==='signal_fuses')"))
            pg.click("#signalsBtn"); pg.click("#signalsPop .sig-opt[data-sig='2']"); wait_idle(pg, 2500)
            check("testigos: monofásico agrega 1 luz y 1 portafusible en riel", pg.evaluate("(project.signals?.pilotLights||[]).length===1 && project.accessories.some(a=>a.type==='signal_fuses'&&a.placed&&a.count===1)"))
            pg.click("#signalsBtn"); pg.click("#signalsPop .sig-opt[data-sig='3']"); wait_idle(pg, 2500)
            check("testigos: trifásico agrega 3 luces (R-S-T) y 3 portafusibles en riel", pg.evaluate("(project.signals?.pilotLights||[]).length===3 && project.accessories.some(a=>a.type==='signal_fuses'&&a.placed&&a.count===3)"))
            # Compatibilidad con el toggle del menú ⋯
            pg.click("#moreBtn"); pg.click("#signalsToggle"); wait_idle(pg, 2500)
            check("testigos: se pueden quitar desde menú", not pg.evaluate("project.accessories.some(a=>a.type==='signal_fuses')"))
            pg.click("#moreBtn"); pg.click("#signalsToggle"); wait_idle(pg, 4000)
            check("testigos: fusibles ubicados en el riel", pg.evaluate("project.accessories.some(a=>a.type==='signal_fuses'&&a.placed&&a.count===project.signals.pilotLights.length)"))
            check("testigos: fusibles dibujados", pg.locator("[data-acc=signal_fuses]").count() == 1)
            check("testigos: tablero sin errores", pg.evaluate("validationResult.errors") == 0, chip(pg))
            pg.click("#viewDoor"); pg.wait_for_timeout(500)
            check("testigos: luces en la puerta", pg.evaluate("project.signals.pilotLights.length") >= 1 and pg.evaluate("[...document.querySelectorAll('#board text')].some(t=>t.textContent.trim()==='R')"))
            pg.click("#viewInt"); pg.wait_for_timeout(300)
            pg.click("#moreBtn"); pg.click("#autoLayout"); wait_idle(pg, 4000)

            # 8b) Vista con la puerta cerrada.
            pg.click("#viewDoor"); wait_idle(pg, 600)
            board = pg.inner_html("#board")
            check("puerta cerrada: placa con el nombre", pg.evaluate("project.project").upper()[:8] in board.upper())
            check("puerta cerrada: cartel de riesgo eléctrico", "RIESGO ELÉCTRICO" in board)
            n_lights = pg.evaluate("(project.signals?.pilotLights||[]).length")
            check("puerta cerrada: un orificio por piloto del unifilar", board.count('fill="url(#gLens)"') == n_lights, f"{n_lights} pilotos")
            box = pg.locator(".viewtoggle").first.bounding_box(); cbox = pg.locator(".canvas").bounding_box()
            check("selector de vista arriba a la izquierda (no lo tapa la tarjeta del equipo)", box["x"] < cbox["x"] + 40 and box["y"] < cbox["y"] + 40)
            pg.click("#viewInt"); wait_idle(pg, 600)
            pg.click("#deviceList .item >> nth=0"); wait_idle(pg, 400)
            known = pg.evaluate("!!knownCode(project.devices[selected])")
            ph = pg.get_attribute("#orderCode", "placeholder")
            check("tarjeta: muestra el código que va a la lista (o que falta)", ("verificado" in ph) if known else ("falta" in ph), ph)
            pg.keyboard.press("Escape")
            check("volver a la vista interior", pg.locator("#board .device").count() == pg.evaluate("project.devices.length"))

            # 9) Exportar.
            pg.click("[data-go=export]"); wait_idle(pg, 1500)
            check("exportar: pantalla", pg.is_visible("#screen-export"))
            for btn, size in (("#exportDxf", 5000), ("#exportSvg", 5000), ("#exportPng", 5000)):
                with pg.expect_download() as dl:
                    pg.click(btn)
                check(f"exportar {btn[7:]}", Path(dl.value.path()).stat().st_size > size)
            # Lección 26: el encuadre de la exportación incluye todo lo dibujado (las cotas salían cortadas) y el PNG no se deforma.
            png = Path(dl.value.path()).read_bytes()
            pw, ph_ = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
            vb = pg.evaluate("contentBounds()")
            check("PNG con la proporción del encuadre (sin deformar)", abs(pw / ph_ - vb["w"] / vb["h"]) < 0.01, f"{pw}x{ph_} vs {vb['w']:.0f}x{vb['h']:.0f}")
            outside = pg.evaluate("""(()=>{fitView();const s=$('board').getBoundingClientRect();return [...$('board').querySelectorAll('text')].filter(t=>{const r=t.getBoundingClientRect();
              return r.width>0&&(r.left<s.left-0.5||r.right>s.right+0.5||r.top<s.top-0.5||r.bottom>s.bottom+0.5)}).map(t=>t.textContent).slice(0,5)})()""")
            check("encuadre: ningún texto (cotas, títulos) queda cortado", not outside, str(outside))
            same_font = pg.evaluate("(()=>{const d=new DOMParser().parseFromString(saveSvg(),'image/svg+xml');return d.documentElement.getAttribute('font-family')===getComputedStyle($('board')).fontFamily})()")
            check("SVG/PNG exportado con la misma letra con la que se calculó el encuadre", same_font)
            spill = pg.evaluate("""[...document.querySelectorAll('#board .device')].flatMap(g=>{const hb=g.querySelector('.hitbox');if(!hb)return [];const r=hb.getBoundingClientRect();
              return [...g.querySelectorAll('text')].filter(t=>t.getAttribute('fill')!=='#1c1c1c'&&t.textContent.trim()).filter(t=>{const b=t.getBoundingClientRect();return b.width>0&&(b.left<r.left-1||b.right>r.right+1)}).map(t=>t.textContent)}).slice(0,5)""")
            check("ningún texto impreso sale del ancho de su equipo", not spill, str(spill))
            small = pg.evaluate("[...document.querySelectorAll('#board .device text[font-weight=\"700\"]')].map(t=>+t.getAttribute('font-size')).filter(f=>f<catalog.layoutRules.labels.fontMinMm-0.01).length")
            check("etiquetas con letra legible (≥ mínimo de reglas_layout)", small == 0, str(small))
            pg.click("#expDoor")
            with pg.expect_download() as dl:
                pg.click("#exportSvg")
            door_svg = Path(dl.value.path()).read_text(encoding="utf-8")
            check("exportar SVG de la puerta cerrada", "RIESGO" in door_svg and dl.value.suggested_filename.endswith("_puerta.svg"), dl.value.suggested_filename)
            check("exportar puerta: vuelve a la vista interior", not pg.evaluate("doorView"))
            pg.click("#expInt")
            with pg.expect_download() as dl:
                pg.click("#exportDxf")
            dxf = Path(dl.value.path()).read_text(encoding="utf-8", errors="ignore")
            check("DXF con la vista de puerta cerrada", "ABB_PUERTA_CERRADA" in dxf and "RIESGO ELECTRICO" in dxf)
            # Lección 33: la ventana del rótulo vivía dentro de la pantalla del editor y en Exportar no se veía.
            pg.click("#exportPlano"); wait_idle(pg, 1500)
            check("plano de fabricación: la ventana se ve desde Exportar", pg.is_visible("#planoForm") and pg.is_visible("label:has(#planoFmtFile)"), pg.inner_text("#planoFmtName"))
            pg.click("#planoCancel")
            check("plano de fabricación: cancelar cierra", not pg.is_visible("#planoPanel"))
            # Excel de equipamiento desde el programa (pedido 2026-11-23).
            pg.click("#exportEquip"); wait_idle(pg, 1000)
            check("excel de equipamiento: la ventana se ve y lista los tableros", pg.is_visible("#equipForm") and pg.locator("#equipBoards input").count() >= 1)
            with pg.expect_download(timeout=120000) as dl:
                pg.click("#equipGo")
            xlsx = Path(tempfile.mkdtemp()) / "eq.xlsx"; dl.value.save_as(xlsx)
            from openpyxl import load_workbook
            ws = load_workbook(xlsx)["Equipamiento eléctrico"]
            check("excel de equipamiento: baja con código, cantidad, circuitos y tableros", all(h in [c.value for c in ws[1]] for h in ("Código", "Cantidad", "Circuitos", "Tableros")) and ws.max_row > 1, ws.max_row)
            # PDF de entrega (pedido 2026-11-23): rótulo completado en la ventana, hojas numeradas.
            pg.click("#exportEntrega"); wait_idle(pg, 1000)
            check("pdf de entrega: la ventana se ve con tableros y campos del rótulo", pg.is_visible("#entregaForm") and pg.locator("#entregaFields input").count() >= 6)
            pg.fill("#entregaFields input[data-key='proyecto']", "Obra E2E")
            with pg.expect_download(timeout=300000) as dl:
                pg.click("#entregaGo")
            pdfp = Path(tempfile.mkdtemp()) / "entrega.pdf"; dl.value.save_as(pdfp)
            import pymupdf
            ed = pymupdf.open(pdfp)
            check("pdf de entrega: carátula, índice, tablero y lista con el rótulo cargado", ed.page_count >= 4 and all(f"de {ed.page_count}" in pgx.get_text() and "Obra E2E" in pgx.get_text() for pgx in ed), ed.page_count)
            pg.click("summary:has-text('Lista de materiales')")
            check("lista de materiales", pg.locator("#bomTable tr").count() > 3)
            codes = pg.eval_on_selector_all("#bomTable tr td:nth-child(2)", "els=>els.map(e=>e.textContent.trim())")
            check("lista: sin códigos dobles ni ids internos", all("+" not in c and "_" not in c for c in codes), str([c for c in codes if "+" in c or "_" in c]))
            with pg.expect_download() as dl:
                pg.click("#exportBom")
            check("descargar CSV", Path(dl.value.path()).stat().st_size > 100)
            pg.click("[data-go=editor] >> nth=-1"); wait_idle(pg, 800)
            check("volver al editor", pg.is_visible("#screen-editor"))

            # 10) Tableros: duplicar, abrir y borrar.
            pg.click(".brand"); wait_idle(pg, 800)
            check("tableros: tarjetas", pg.locator(".card-p").count() >= 1)
            check("tableros: tarjeta con gabinete y fecha", "·" in pg.inner_text(".card-p >> nth=0"))
            pg.click("[data-dup=ts4]"); wait_idle(pg, 4000)
            pid = pg.evaluate("projectId")
            check("duplicar tablero", pid != "ts4", pid)
            check("duplicado dentro de normativa", chip_ok(pg), chip(pg))
            pg.click(".brand"); wait_idle(pg, 800)
            pg.click(f"[data-del='{pid}']"); wait_idle(pg, 2500)
            check("borrar tablero", pg.evaluate("projectId") == "ts4")

            # 11) Importar cada PDF de ejemplo desde Tableros.
            for pdf in PDFS:
                pg.goto(url + "/?id=ts4#projects"); pg.reload(); wait_idle(pg, 4000)
                n_proj = pg.locator(".card-p").count()
                pg.set_input_files("#pdfNew", str(pdf))
                name = pdf.stem[-12:]
                if "GENERAL" not in pdf.stem:
                    wait_idle(pg, 7000)
                if "GENERAL" in pdf.stem:  # unifilar de toda la planta: no entra en un gabinete; no debe quedar un tablero roto
                    try:
                        pg.wait_for_function("document.getElementById('message').textContent.includes('tableros distintos')", timeout=20000); ok = True
                    except Exception:
                        ok = False
                    check(f"importar {name}: avisa varios tableros", ok, pg.inner_text("#message")[:90])
                    check(f"importar {name}: no deja tablero roto", pg.is_visible("#screen-projects") and pg.locator(".card-p").count() == n_proj)
                    continue
                check(f"importar {name}: abre el editor", pg.is_visible("#screen-editor"))
                check(f"importar {name}: con equipos", pg.evaluate("project.devices.length") > 0, str(pg.evaluate("project.devices.length")))
                check(f"importar {name}: dentro de normativa", chip_ok(pg), chip(pg))
                sc = pg.evaluate("project.sourceCheck")
                check(f"importar {name}: verificado contra el unifilar", bool(sc) and sc["checked"] > 0 and not sc["issues"] and pg.is_hidden("#verifPanel"),
                      str(sc and (sc["checked"], len(sc["issues"]))))
                check(f"importar {name}: nombre del tablero corto", "Unifilares" not in pg.inner_text("#projectName"), pg.inner_text("#projectName"))
                short = pg.inner_text("#projectName"); n_dev = pg.evaluate("project.devices.length")
                pg.click(".brand"); wait_idle(pg, 2500)
                card = pg.inner_text(".card-p.current") if pg.locator(".card-p.current").count() else ""
                check(f"importar {name}: tarjeta actualizada al volver", short in card and f"{n_dev} equipo" in card, card[:80])

            # 12) Simulación de usuario final de las mejoras P1–P4 (térmico, candado, comparador, regla, puerta, borneras, precios, perfiles, etiquetas, checklist, diff, obra y CSV).
            pg.goto(f"{url}/?id=ts4#editor", wait_until="networkidle"); wait_idle(pg, 1500)
            t0 = pg.inner_text("#thermalBtnLabel")
            check("P1 térmico: botón muestra temperatura en °C", "°C" in t0, t0)
            pg.click("#thermalBtn"); pg.select_option("#thermalMounting", "wall_flush"); wait_idle(pg, 800)
            t1 = pg.inner_text("#thermalBtnLabel")
            pg.check("#thermalVent"); wait_idle(pg, 800)
            t2 = pg.inner_text("#thermalBtnLabel")
            check("P1 térmico: montaje embutido y ventilación forzada actualizan T interna", t1 != t0 and t2 != t1, f"{t0} -> {t1} -> {t2}")
            pg.keyboard.press("Escape")
            pg.click("#lockEnclosureBtn"); pg.wait_for_timeout(200)
            check("P1 candado: fija y destraba el gabinete", "Fijo" in pg.inner_text("#lockEnclosureBtn") and pg.evaluate("!!project.lockEnclosure"))
            pg.click("#lockEnclosureBtn"); pg.wait_for_timeout(200)
            pg.click("#moreBtn"); pg.click("#compareLayoutsBtn"); wait_idle(pg, 1800)
            check("P1 comparador: muestra alternativas KD y GD", pg.is_visible("#comparePanel") and pg.locator("#compareGrid .compare-card").count() == 2)
            pg.click("#compareClose"); pg.wait_for_timeout(200)
            pg.click("#measureBtn"); pg.wait_for_timeout(200)
            b_box = pg.locator("#board").bounding_box()
            pg.mouse.click(b_box["x"] + b_box["width"] * 0.35, b_box["y"] + b_box["height"] * 0.4)
            pg.wait_for_timeout(150)
            pg.mouse.click(b_box["x"] + b_box["width"] * 0.65, b_box["y"] + b_box["height"] * 0.55)
            pg.wait_for_timeout(300)
            check("P3 regla: mide distancia en mm sobre el SVG", pg.locator("#measureOverlay").count() == 1)
            pg.click("#measureBtn"); pg.wait_for_timeout(150)
            pg.click("#viewDoor"); pg.wait_for_timeout(400)
            pg.click("#signalsBtn"); pg.click("#signalsPop .sig-opt[data-sig='3']"); wait_idle(pg, 1500)
            pg.click("#signalsBtn"); pg.select_option("#pilotColorSel", "verde"); pg.wait_for_timeout(300); pg.keyboard.press("Escape")
            check("P2 puerta: color verde en testigos", "#16a34a" in pg.inner_html("#board"))
            pg.click("#addDoorElBtn"); pg.select_option("#doorElType", "multimedidor-96"); pg.fill("#doorElText", "M4M"); pg.click("#doorElForm button[type=submit]"); pg.wait_for_timeout(400)
            check("P2 puerta: elemento agregado en puerta cerrada", pg.locator("#board .door-el").count() >= 1)
            pg.click("#viewInt"); pg.wait_for_timeout(300)
            pg.click("#moreBtn"); pg.fill("#projectObra", "Obra Demo"); pg.dispatch_event("#projectObra", "change"); pg.check("#terminalBlockToggle"); pg.wait_for_timeout(400)
            pg.click("#showBornerasBtn"); wait_idle(pg, 800)
            check("P2 borneras: planilla con bornes de salida", pg.is_visible("#bornerasPanel") and pg.locator("#bornerasBody tr").count() > 0)
            pg.click("#bornerasClose"); pg.wait_for_timeout(200)
            pg.click("button[data-go='export']"); wait_idle(pg, 1200)
            check("P1 exportar: revisión geométrica y eléctrica separadas", pg.is_visible("#exportGeoChk") and pg.is_visible("#exportElecChk"))
            with pg.expect_download() as dl_et:
                pg.click("#exportEtiquetas")
            check("P2 etiquetas: descarga PDF 1:1 válido", Path(dl_et.value.path()).read_bytes().startswith(b"%PDF"))
            with pg.expect_download() as dl_chk:
                pg.click("#exportChecklist")
            check("P4 acta normativa: descarga PDF válido", Path(dl_chk.value.path()).read_bytes().startswith(b"%PDF"))
            if workspace:
                tbl_csv = Path(workspace.name) / "TS_CSV.csv"
                tbl_csv.write_text("Circuito;Descripcion;Polos;In;Curva;Icu;Tipo;Cable;Longitud\nC1;Luz;1P;16;C;10;termo;2x2.5+1G2.5;15\nC2;Tomas;2P;20;C;10;termo;2x4+1G4;20\n", encoding="utf-8")
                pg.click("button[data-go='projects']"); wait_idle(pg, 1000)
                pg.click("#toggleObraTreeBtn"); wait_idle(pg, 600)
                check("P3 árbol de obra: agrupa Obra Demo", pg.is_visible("#obraTreeBox") and "Obra Demo" in pg.inner_text("#obraTreeBox"))
                pg.set_input_files("#tableImportFile", str(tbl_csv))
                pg.wait_for_load_state("networkidle"); wait_idle(pg, 1500)
                check("P4 importar CSV: arma tablero ≥2P con llenado de canaletas", pg.evaluate("project.devices.length===2 && project.devices.every(d=>(d.poles||2)>=2)") and pg.evaluate("Math.max(0,...(project.accessories||[]).filter(a=>a.type==='wiring_duct').map(a=>a.fillPct||0))>0"))

            check("sin errores de JavaScript", not errors, "; ".join(errors[:3]))
            browser.close()
    finally:
        if server:
            server.terminate()
            server.wait(10)
        if workspace:
            workspace.cleanup()
    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} OK" + (f" · fallan: {', '.join(failed)}" if failed else ""))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
