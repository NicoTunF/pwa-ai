"""Generación de informes PDF a partir de una respuesta del chat (título, cifras, texto y tabla).

Usa fpdf2 con las fuentes incluidas en PDF (Helvetica), que solo cubren Latin-1: lo que el
modelo escriba fuera de eso (flechas, comillas tipográficas) se reemplaza por su equivalente simple.
"""

import re
from datetime import datetime
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos

LOGO = Path(__file__).parent / "assets" / "logo.png"

# Colores de marca Tuniche
VERDE = (47, 122, 52)        # títulos y cifras
VERDE_CLARO = (234, 245, 234)  # franja de cifras
NEGRO = (36, 32, 33)
GRIS = (89, 89, 89)
GRIS_CLARO = (191, 191, 191)
FONDO_FILA = (244, 244, 244)

MAX_FILAS = 2000

_REEMPLAZOS = {"→": "->", "←": "<-", "…": "...", "—": "-", "–": "-", "•": "-", "·": "-", "“": '"', "”": '"',
               "‘": "'", "’": "'", "≥": ">=", "≤": "<=", " ": " "}


def _txt(valor) -> str:
    """Texto que la fuente puede dibujar: sin markdown y solo con caracteres Latin-1."""
    s = "" if valor is None else str(valor)
    for a, b in _REEMPLAZOS.items():
        s = s.replace(a, b)
    return s.encode("latin-1", "replace").decode("latin-1")


def _celda(valor, es_medida: bool, es_porcentaje: bool) -> str:
    if valor is None or valor == "":
        return ""
    if es_medida and isinstance(valor, (int, float)) and not isinstance(valor, bool):
        if es_porcentaje:
            return f"{valor:.1f}".replace(".", ",")
        return f"{int(round(valor)):,}".replace(",", ".")
    return _txt(valor)


class _Informe(FPDF):
    titulo = ""

    def header(self):
        if LOGO.exists():
            self.image(str(LOGO), x=self.l_margin, y=8, h=11)
        self.set_xy(self.l_margin, 9)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*GRIS)
        self.cell(0, 4, _txt("Recepción de fruta"), align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.cell(0, 4, _txt(self.titulo), align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(*GRIS_CLARO)
        self.line(self.l_margin, 22, self.w - self.r_margin, 22)
        self.set_y(26)

    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*GRIS)
        self.cell(0, 5, _txt(f"Generado el {datetime.now():%d-%m-%Y %H:%M} · Tuniche Fruits"), align="L")
        self.cell(0, 5, f"{self.page_no()} / {{nb}}", align="R")


def build_pdf(title: str, columns: list[str], rows: list[list], measures: list[str] | None = None,
              info: list[str] | None = None, lead: str = "", stats: list[dict] | None = None,
              details: list[dict] | None = None, points: list[str] | None = None) -> bytes:
    measures = set(measures or [])
    rows = rows[:MAX_FILAS]
    # Con muchas columnas la hoja va apaisada
    pdf = _Informe(orientation="L" if len(columns) > 6 else "P", unit="mm", format="A4")
    pdf.titulo = title
    pdf.alias_nb_pages()
    pdf.set_margins(14, 14, 14)
    pdf.set_auto_page_break(True, margin=16)
    pdf.add_page()
    ancho = pdf.w - pdf.l_margin - pdf.r_margin

    pdf.set_font("Helvetica", "B", 16)
    pdf.set_text_color(*VERDE)
    pdf.multi_cell(ancho, 8, _txt(title), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(*GRIS)
    for linea in info or []:
        pdf.multi_cell(ancho, 4.5, _txt(linea), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(2)

    if lead:
        pdf.set_font("Helvetica", "", 10.5)
        pdf.set_text_color(*NEGRO)
        # El texto del chat puede traer **negritas** y listas con guion
        pdf.multi_cell(ancho, 5.2, _txt(re.sub(r"^\s*[-*]\s+", "- ", lead, flags=re.M)), markdown=True,
                       new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(2)

    if stats:
        n = len(stats)
        w = ancho / n
        y = pdf.get_y()
        pdf.set_fill_color(*VERDE_CLARO)
        pdf.rect(pdf.l_margin, y, ancho, 15, style="F")
        for i, s in enumerate(stats):
            x = pdf.l_margin + i * w
            pdf.set_xy(x + 3, y + 2)
            pdf.set_font("Helvetica", "B", 12)
            pdf.set_text_color(*VERDE)
            pdf.cell(w - 6, 6, _txt(s.get("value")))
            pdf.set_xy(x + 3, y + 8.5)
            pdf.set_font("Helvetica", "", 8)
            pdf.set_text_color(*GRIS)
            pdf.cell(w - 6, 4, _txt(s.get("label")))
        pdf.set_y(y + 18)

    if details:
        pdf.set_font("Helvetica", "", 9)
        for d in details:
            pdf.set_text_color(*GRIS)
            pdf.cell(62, 5, _txt(d.get("label")))
            pdf.set_text_color(*NEGRO)
            pdf.multi_cell(ancho - 62, 5, _txt(d.get("value")), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(1.5)

    if points:
        pdf.set_font("Helvetica", "", 9.5)
        pdf.set_text_color(*NEGRO)
        for p in points:
            pdf.multi_cell(ancho, 4.8, _txt(f"- {p}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(2)

    if columns and rows:
        _tabla(pdf, columns, rows, measures, ancho)

    return bytes(pdf.output())


def _tabla(pdf: FPDF, columns: list[str], rows: list[list], measures: set, ancho: float) -> None:
    porcentajes = {c for c in columns if "%" in c}
    textos = [[_celda(r[j] if j < len(r) else "", columns[j] in measures, columns[j] in porcentajes)
               for j in range(len(columns))] for r in rows]
    cabeceras = [_txt(c) for c in columns]

    # Ancho de cada columna según su contenido, repartiendo lo que sobre o falte
    pdf.set_font("Helvetica", "", 8.5)
    naturales = []
    for j, cab in enumerate(cabeceras):
        muestra = [cab, *(fila[j] for fila in textos[:300])]
        naturales.append(min(max(pdf.get_string_width(m) for m in muestra) + 5, 85))
    factor = ancho / sum(naturales)
    anchos = [w * factor for w in naturales]
    alineacion = ["R" if columns[j] in measures else "L" for j in range(len(columns))]

    def cabecera():
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.set_fill_color(*VERDE)
        pdf.set_text_color(255, 255, 255)
        for j, cab in enumerate(cabeceras):
            pdf.cell(anchos[j], 7, _recortar(pdf, cab, anchos[j]), align=alineacion[j], fill=True)
        pdf.ln(7)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(*NEGRO)

    cabecera()
    for i, fila in enumerate(textos):
        if pdf.get_y() + 6 > pdf.h - 16:
            pdf.add_page()
            cabecera()
        pdf.set_fill_color(*FONDO_FILA)
        for j, texto in enumerate(fila):
            pdf.cell(anchos[j], 6, _recortar(pdf, texto, anchos[j]), align=alineacion[j], fill=i % 2 == 1)
        pdf.ln(6)


def _recortar(pdf: FPDF, texto: str, ancho: float) -> str:
    """El texto, cortado con puntos suspensivos si no cabe en la celda."""
    if pdf.get_string_width(texto) <= ancho - 2:
        return texto
    while texto and pdf.get_string_width(texto + "...") > ancho - 2:
        texto = texto[:-1]
    return texto + "..."
