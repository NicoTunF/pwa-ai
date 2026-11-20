"""Pruebas de las mejoras del punto 6: totales con condición, exportación de la tabla completa,
verificación del texto por dominio, acumulados ya calculados y valoración de respuestas. Sin modelo.

    python eval/test_mejoras.py
"""

import os
import sys
import tempfile
from pathlib import Path

os.environ["HISTORIAL_DB"] = str(Path(tempfile.mkdtemp()) / "prueba.db")
os.environ["IA_MODO"] = "reglas"
sys.path.insert(0, str(Path(__file__).resolve().parent))

import evaluar  # noqa: E402,F401  (deja la base simulada)
from fastapi import HTTPException  # noqa: E402

from app import chat, dominios, historial, main  # noqa: E402

fallas = 0


def check(nombre, obtenido, esperado):
    global fallas
    ok = obtenido == esperado
    fallas += not ok
    print(f"{'ok   ' if ok else 'FALLA'} {nombre}" + ("" if ok else f"\n        obtuve   {obtenido}\n        esperaba {esperado}"))


# ---------- 6.3 totales de las filas que cumplen una condición ----------
r = chat.answer("variedades con más de 20 toneladas", {})
a = r["answer"]
check("condición: las cifras destacadas son las de las filas que cumplen",
      [(s["label"], s["value"]) for s in a["stats"]],
      [("Cumplen la condición", "11 de 30"), ("Kilos de esas filas", "275.077 kg"), ("Parte del total", "59,1%")])
check("condición: el total queda como referencia", a["details"][0]["label"], "Kilos sin la condición")
check("condición: la suma calza con la tabla", sum(row[4] for row in r["table"]["rows"]), 275077)

r2 = chat.answer("solo los que tienen más de 25 toneladas", chat.answer("kilos por variedad", {})["context"])
check("ajuste con condición: dice cuánto suman", [p for p in r2["answer"]["points"] if "suman" in p],
      ["Las 6 filas que cumplen suman 165.042 kg: 35,5% del total."])

r3 = chat.answer("variedades con más de 15.000 cajas embaladas", {})
check("condición en packing: suma cajas, no kilos", r3["answer"]["stats"][1]["label"], "Cajas de esas filas")

# ---------- 6.4 exportar la tabla completa ----------
ctx = chat.answer("kilos por variedad, solo los 5 primeros", {})
tabla, visible = ctx["context"]["_tabla"], ctx["table"]
check("en pantalla hay 5 filas de 30", (len(visible["rows"]), tabla["total"]), (5, 30))
cuerpo = main.ExportRequest(title="x", columns=visible["columns"], rows=visible["rows"], measures=visible["measures"], tabla=tabla)
columnas, filas, _ = main._tabla_a_exportar(cuerpo)
check("se exportan las 30 con las mismas columnas", (len(filas), columnas), (30, visible["columns"]))
ordenada = chat.answer("ordénala por bins de menor a mayor", ctx["context"])
cuerpo = main.ExportRequest(title="x", columns=ordenada["table"]["columns"], rows=ordenada["table"]["rows"],
                            tabla=ordenada["context"]["_tabla"])
_, filas, _ = main._tabla_a_exportar(cuerpo)
check("respeta el orden que dejó el usuario", [f[0] for f in filas[:2]], [f[0] for f in ordenada["table"]["rows"][:2]])
cuerpo = main.ExportRequest(title="x", columns=["Otra"], rows=[[1]], tabla=tabla)
check("si la tabla guardada no es la del mensaje, exporta lo mostrado", main._tabla_a_exportar(cuerpo)[1], [[1]])
cuerpo = main.ExportRequest(title="x", columns=["A"], rows=[[1]], tabla={"columns": "roto"})
check("una tabla mal formada no rompe la exportación", main._tabla_a_exportar(cuerpo)[1], [[1]])
check("genera el Excel y el PDF", (main.export_xlsx(main.ExportRequest(title="x", columns=visible["columns"], rows=visible["rows"], tabla=tabla)).status_code,
                                   main.export_pdf(main.PdfRequest(title="x", columns=visible["columns"], rows=visible["rows"], tabla=tabla)).status_code), (200, 200))

# ---------- 6.2 verificación del texto ----------
datos = {"title": "Cajas embaladas por calibre", "stats": [{"label": "Cajas embaladas", "value": "183.693"}]}
chat._estado.dom = dominios.PACKING
check("packing: «kilos procesados» se descarta", chat._afirma_de_mas("Se embalaron 183.693 cajas, con 599.570 kilos procesados.", datos, "cajas por calibre"), True)
check("packing: «embaladas» pasa", chat._afirma_de_mas("Se embalaron 183.693 cajas.", datos, "cajas por calibre"), False)
check("packing: si la pregunta lo dice, pasa", chat._afirma_de_mas("De lo procesado, se embalaron 183.693 cajas.", datos, "cajas embaladas de lo procesado"), False)
chat._estado.dom = dominios.EXISTENCIA
check("existencia: «la variedad EXPORTACION» se descarta", chat._afirma_de_mas("La variedad EXPORTACION lidera con 77.113 kg.", {}, "existencia por tipo de fruta"), True)
check("existencia: «el tipo EXPORTACION» pasa", chat._afirma_de_mas("El tipo EXPORTACION lidera con 77.113 kg.", {}, "existencia por tipo de fruta"), False)
chat._estado.dom = dominios.PROCESO
check("proceso: «kilos recibidos» se descarta", chat._afirma_de_mas("De los 900.294 kg recibidos se procesaron 694.051.", {}, "y cuanto se proceso"), True)
out = chat._totales_dom(dominios.PACKING, {}, "Calibre")
chat._estado.dom = dominios.PACKING
check("al modelo le llega cómo nombrar las cifras", "EMBALADOS" in chat._datos(out).get("como_decirlo", ""), True)
chat._estado.dom = None
check("en recepción no hay guía ni palabras ajenas", ("como_decirlo" in chat._datos(chat.answer("kilos por variedad", {})),
                                                      chat._afirma_de_mas("Se procesaron 10 kg.", {}, "")), (False, False))

t = chat._tabla_compacta(["Productor", "Kilos", "% Kilos"], [["A", 600, 60.0], ["B", 300, 30.0], ["C", 100, 10.0]], 3)
check("porcentaje acumulado ya calculado", t["porcentaje_acumulado_desde_el_primero"], ["60,0%", "90,0%", "100,0%"])
check("los tres primeros con su porcentaje pasan la verificación",
      chat.cifras_ok("Los dos primeros suman 900 kg, el 90,0% del total.", {"tabla": t}), True)
t = chat._tabla_compacta(["Calibre", "Cajas", "% Cajas"], [["JD", 500, 50.0], ["J", 500, 50.0]], 2)
check("acumulado de cajas en packing", t["cajas_acumulados_desde_el_primero"], ["500", "1.000"])

# ---------- 6.1 valoración ----------
ana, beto = {"rut": "1-9", "name": "Ana"}, {"rut": "2-7", "name": "Beto"}


def valorar(usuario, **campos):
    try:
        return main.valorar(main.Valoracion(**campos), usuario)["ok"]
    except HTTPException as err:
        return err.status_code


def guardadas():
    with historial._lock:
        return historial._db().execute("SELECT rut, mensaje, valor, pregunta FROM valoraciones ORDER BY rut, mensaje").fetchall()


check("guarda «me sirvió»", valorar(ana, mensaje="mensaje-0001", valor=1, pregunta="kilos por variedad", titulo="Kilos por variedad"), True)
check("otro usuario, misma respuesta", valorar(beto, mensaje="mensaje-0001", valor=-1), True)
check("cambiar de opinión reemplaza", valorar(ana, mensaje="mensaje-0001", valor=-1), True)
check("queda una por usuario y respuesta", guardadas(), [("1-9", "mensaje-0001", -1, "kilos por variedad"), ("2-7", "mensaje-0001", -1, "")])
check("valor 0 la quita", (valorar(ana, mensaje="mensaje-0001", valor=0), len(guardadas())), (True, 1))
check("valor inválido se rechaza", valorar(ana, mensaje="mensaje-0001", valor=5), 422)
check("identificador inválido se rechaza", valorar(ana, mensaje="x", valor=1), 422)
ruta = next(r for r in main.app.routes if getattr(r, "path", "") == "/api/valoraciones")
check("la ruta exige sesión", "exigir_sesion" in {d.call.__name__ for d in ruta.dependant.dependencies}, True)

print()
print("Todo bien." if not fallas else f"{fallas} fallas.")
sys.exit(1 if fallas else 0)
