"""Arma el banco de ejemplos (`app/ejemplos_recepcion.json`) con las preguntas que `validar_bd.py`
comprobó contra la base: solo entran las correctas, con el plan que dio el modelo.

Las fechas y temporadas se guardan como marcas ({AYER}, {MES:11:ini}, {TEMPORADA}...) calculadas para
el día en que se validó, para que el ejemplo siga siendo correcto otro día (ver app/ejemplos.py).

    python eval/armar_banco.py                               # desde resultados/validacion_recepcion.json
    python eval/armar_banco.py --resultados otro.json --agregar
"""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent))

from app import ejemplos  # noqa: E402

OBLIGATORIOS = ("intencion", "agrupar_por", "desde", "hasta", "usa_filtros_anteriores")


def limpiar(plan: dict) -> dict:
    """Como pide las instrucciones: los obligatorios siempre, del resto solo los que tienen valor.
    Los lados de una comparación se piden en una segunda llamada: no van en el ejemplo."""
    return {k: v for k, v in plan.items()
            if k not in ("comparar_a", "comparar_b") and (k in OBLIGATORIOS or v not in ("", 0, [], None, False))}


def con_marcas(texto: str, valores: dict[str, str]) -> str:
    # Primero los valores más largos y, entre fechas iguales, las marcas más específicas
    for marca, valor in sorted(valores.items(), key=lambda kv: (-len(kv[1]), ":" in kv[0], kv[0])):
        texto = texto.replace(valor, "{" + marca + "}")
    return texto


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--resultados", default=str(AQUI / "resultados" / "validacion_recepcion.json"))
    ap.add_argument("--salida", default=str(ejemplos.ARCHIVO))
    ap.add_argument("--agregar", action="store_true", help="suma al banco existente en vez de reemplazarlo")
    args = ap.parse_args()

    datos = json.loads(Path(args.resultados).read_text(encoding="utf-8"))
    dia = date.fromisoformat(datos["fecha"])
    valores = ejemplos.marcas(dia, datos["temporadas"]["actual"], datos["temporadas"]["pasada"])
    repetidos = {v for v in valores.values() if list(valores.values()).count(v) > 1}
    if repetidos:
        print(f"Aviso: el {dia} hay marcas con la misma fecha {sorted(repetidos)}; se usa la más específica")

    banco = json.loads(Path(args.salida).read_text(encoding="utf-8")) if args.agregar and Path(args.salida).exists() else []
    vistos = {ejemplos.normalizar(e["pregunta"]) + "|" + e["entrada"] for e in banco}
    nuevos = saltados = 0
    for r in datos["resultados"]:
        ultimo = (r.get("planes") or [{}])[-1]
        if r.get("estado") != "ok" or ultimo.get("motor") != "ia" or not ultimo.get("plan") or not ultimo.get("entrada"):
            saltados += 1
            continue
        ej = {
            "id": r["id"],
            "pregunta": ultimo["pregunta"],
            "entrada": con_marcas(ultimo["entrada"], valores),
            "plan": json.loads(con_marcas(json.dumps(limpiar(ultimo["plan"]), ensure_ascii=False), valores)),
        }
        clave = ejemplos.normalizar(ej["pregunta"]) + "|" + ej["entrada"]
        if clave in vistos:
            continue
        vistos.add(clave)
        banco.append(ej)
        nuevos += 1
    Path(args.salida).write_text(json.dumps(banco, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{nuevos} ejemplos nuevos ({saltados} saltados: incorrectos o sin la IA). Banco: {len(banco)} en {args.salida}")


if __name__ == "__main__":
    main()
