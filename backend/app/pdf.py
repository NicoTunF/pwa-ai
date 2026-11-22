"""Generación de informes PDF a partir de una respuesta del chat (título, cifras, texto y tabla).

El formato sigue el de los informes de planta de Tuniche (referencia: informe de calidad de fruta a
proceso): sobrio, en negro y grises, con el logo y el título arriba, secciones con título en mayúsculas
subrayado, recuadros con borde fino para las cifras y tablas con cabecera gris.

Usa fpdf2 con las fuentes incluidas en PDF (Helvetica), que solo cubren Latin-1: lo que el
modelo escriba fuera de eso (flechas, comillas tipográficas) se reemplaza por su equivalente simple.
"""

import re
from datetime import datetime
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos

LOGO = Path(__file__).parent / "assets" / "logo.png"

# Paleta del formato de referencia: negro y grises, con un gris azulado para lo destacado
NEGRO = (0, 0, 0)
GRIS = (107, 107, 115)          # etiquetas y notas
GRIS_FONDO = (237, 237, 242)    # cabeceras de tabla y recuadro de cifras
PIZARRA = (92, 102, 122)        # filas de total
LINEA = (64, 64, 64)            # subrayado de las secciones
BORDE = (190, 190, 198)         # bordes de recuadros y tablas

MAX_FILAS = 2000
MARGEN = 14
PIE = 14                        # alto reservado al pie de página

_REEMPLAZOS = {"→": "->", "←": "<-", "…": "...", "—": "-", "–": "-", "•": "-", "“": '"', "”": '"',
               "‘": "'", "’": "'", "≥": ">=", "≤": "<=", " ": " "}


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
    subtitulo = ""
    emitido = ""

    def header(self):
        x = self.l_margin
        if LOGO.exists():
            self.image(str(LOGO), x=x, y=9, h=11)
            x += 30
        ancho = self.w - self.r_margin - x - 42
        # Tres líneas, como en la referencia: tipo de informe, título en negrita y a qué corresponde
        self.set_xy(x, 9)
        self.set_font("Helvetica", "", 6.5)
        self.set_text_color(*NEGRO)
        self.cell(ancho, 3.4, "INFORME DE CONSULTA DE FRUTA", new_x=XPos.LEFT, new_y=YPos.NEXT)
        self.set_font("Helvetica", "B", 10)
        self.cell(ancho, 4.8, _recortar(self, _txt(self.titulo).upper(), ancho), new_x=XPos.LEFT, new_y=YPos.NEXT)
        self.set_font("Helvetica", "B", 6.5)
        self.set_text_color(*GRIS)
        self.cell(ancho, 3.4, _recortar(self, _txt(self.subtitulo).upper(), ancho))
        self.set_xy(self.w - self.r_margin - 42, 9)
        self.set_font("Helvetica", "", 6.5)
        self.cell(42, 3.4, _txt(f"Emitido {self.emitido}"), align="R")
        self.set_draw_color(*BORDE)
        self.set_line_width(0.2)
        self.line(self.l_margin, 23, self.w - self.r_margin, 23)
        self.set_y(28)

    def footer(self):
        self.set_y(-10)
        self.set_font("Helvetica", "", 6)
        self.set_text_color(*GRIS)
        self.cell(0, 4, _txt("Tuniche Fruits · Consulta de fruta · Cifras calculadas al momento de la consulta"), align="L")
        self.set_x(self.l_margin)
        self.cell(0, 4, _txt(f"{_recortar(self, _txt(self.titulo), 90)} · pág. {self.page_no()}/{{nb}}"), align="R")

    # ---------- piezas del formato ----------

    @property
    def ancho(self) -> float:
        return self.w - self.l_margin - self.r_margin

    def cabe(self, alto: float) -> None:
        """Pasa a otra página si lo que viene no cabe entero."""
        if self.get_y() + alto > self.h - PIE:
            self.add_page()

    def seccion(self, titulo: str, nota: str = "", alto_siguiente: float = 12) -> None:
        """Título de sección: mayúsculas en negrita, con una línea debajo y una nota chica a la derecha."""
        self.cabe(7 + alto_siguiente)
        self.ln(2.5)
        y = self.get_y()
        self.set_font("Helvetica", "B", 8)
        self.set_text_color(*NEGRO)
        self.cell(self.ancho / 2, 4.5, _txt(titulo).upper())
        if nota:
            self.set_font("Helvetica", "", 6)
            self.set_text_color(*GRIS)
            self.cell(self.ancho / 2, 4.5, _txt(nota), align="R")
        self.set_draw_color(*LINEA)
        self.set_line_width(0.35)
        self.line(self.l_margin, y + 5, self.w - self.r_margin, y + 5)
        self.set_y(y + 7)


def build_pdf(title: str, columns: list[str], rows: list[list], measures: list[str] | None = None,
              info: list[str] | None = None, lead: str = "", stats: list[dict] | None = None,
              details: list[dict] | None = None, points: list[str] | None = None) -> bytes:
    measures = set(measures or [])
    total_filas = len(rows)
    rows = rows[:MAX_FILAS]
    # Lo que acompaña al título: los filtros van bajo él; el resto son notas al final
    filtros = ""
    notas = []
    for linea in info or []:
        linea = str(linea).strip()
        if linea.lower().startswith("filtros:"):
            filtros = linea.split(":", 1)[1].strip()
        elif linea and not linea.lower().startswith("exportado el"):
            notas.append(linea)
    if total_filas > len(rows):
        notas.append(f"El informe muestra las primeras {len(rows):,} filas de {total_filas:,}.".replace(",", "."))

    # Con muchas columnas la hoja va apaisada
    pdf = _Informe(orientation="L" if len(columns) > 6 else "P", unit="mm", format="A4")
    pdf.titulo = title
    pdf.subtitulo = filtros or "Sin filtros"
    pdf.emitido = f"{datetime.now():%d-%m-%Y %H:%M}"
    pdf.alias_nb_pages()
    pdf.set_margins(MARGEN, MARGEN, MARGEN)
    pdf.set_auto_page_break(True, margin=PIE)
    pdf.add_page()

    if stats:
        _cifras(pdf, stats)
    if lead:
        pdf.seccion("Resumen")
        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(*NEGRO)
        # El texto del chat puede traer **negritas** y listas con guion
        pdf.multi_cell(pdf.ancho, 4.4, _txt(re.sub(r"^\s*[-*]\s+", "- ", lead, flags=re.M)), markdown=True,
                       new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    if details:
        _detalle(pdf, details)
    if columns and rows:
        n = f"{len(rows):,}".replace(",", ".")
        pdf.seccion("Datos", f"{n} {'fila' if len(rows) == 1 else 'filas'}", alto_siguiente=18)
        _tabla(pdf, columns, rows, measures)
    if points or notas:
        pdf.seccion("Observaciones")
        pdf.set_font("Helvetica", "", 7.5)
        pdf.set_text_color(*NEGRO)
        for p in [*(points or []), *notas]:
            pdf.multi_cell(pdf.ancho, 4, _txt(p), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    return bytes(pdf.output())


def _cifras(pdf: _Informe, stats: list[dict]) -> None:
    """Recuadro gris con las cifras destacadas: etiqueta chica arriba y el valor grande, centrados."""
    stats = stats[:6]
    alto = 21
    pdf.cabe(alto + 2)
    y = pdf.get_y()
    pdf.set_fill_color(*GRIS_FONDO)
    pdf.set_draw_color(*BORDE)
    pdf.set_line_width(0.2)
    pdf.rect(pdf.l_margin, y, pdf.ancho, alto, style="DF")
    pdf.set_xy(pdf.l_margin + 3, y + 2)
    pdf.set_font("Helvetica", "B", 6.5)
    pdf.set_text_color(*NEGRO)
    pdf.cell(40, 3.5, "CIFRAS")
    w = pdf.ancho / len(stats)
    for i, s in enumerate(stats):
        x = pdf.l_margin + i * w
        pdf.set_xy(x, y + 6.5)
        pdf.set_font("Helvetica", "", 6.5)
        pdf.set_text_color(*GRIS)
        pdf.cell(w, 3.5, _recortar(pdf, _txt(s.get("label")), w), align="C")
        valor = _txt(s.get("value"))
        tamano = 15
        pdf.set_font("Helvetica", "B", tamano)
        while tamano > 8 and pdf.get_string_width(valor) > w - 4:
            tamano -= 1
            pdf.set_font("Helvetica", "B", tamano)
        pdf.set_xy(x, y + 10.5)
        pdf.set_text_color(*NEGRO)
        pdf.cell(w, 8, valor, align="C")
    pdf.set_y(y + alto + 1)


def _detalle(pdf: _Informe, details: list[dict]) -> None:
    """Pares etiqueta / valor en recuadros de borde fino, a dos columnas."""
    pdf.seccion("Detalle")
    columnas = 2 if len(details) > 1 else 1
    separacion = 4
    w = (pdf.ancho - separacion * (columnas - 1)) / columnas
    alto = 5
    pdf.set_draw_color(*BORDE)
    pdf.set_line_width(0.15)
    for i in range(0, len(details), columnas):
        pdf.cabe(alto)
        y = pdf.get_y()
        for j, d in enumerate(details[i:i + columnas]):
            x = pdf.l_margin + j * (w + separacion)
            pdf.rect(x, y, w, alto)
            pdf.set_xy(x + 1.5, y)
            pdf.set_font("Helvetica", "", 7)
            pdf.set_text_color(*GRIS)
            etiqueta = _recortar(pdf, _txt(d.get("label")), w * 0.55)
            pdf.cell(w * 0.55, alto, etiqueta)
            pdf.set_font("Helvetica", "B", 7)
            pdf.set_text_color(*NEGRO)
            pdf.cell(w * 0.45 - 3, alto, _recortar(pdf, _txt(d.get("value")), w * 0.45 - 3), align="R")
        pdf.set_y(y + alto)


def _tabla(pdf: _Informe, columns: list[str], rows: list[list], measures: set) -> None:
    """Tabla con cabecera gris en negrita y rejilla fina. Las filas de total van en gris azulado."""
    ancho = pdf.ancho
    porcentajes = {c for c in columns if "%" in c}
    textos = [[_celda(r[j] if j < len(r) else "", columns[j] in measures, columns[j] in porcentajes)
               for j in range(len(columns))] for r in rows]
    cabeceras = [_txt(c) for c in columns]

    # Ancho de cada columna según su contenido, repartiendo lo que sobre o falte
    pdf.set_font("Helvetica", "B", 7.5)
    naturales = []
    for j, cab in enumerate(cabeceras):
        muestra = [cab, *(fila[j] for fila in textos[:300])]
        naturales.append(min(max(pdf.get_string_width(m) for m in muestra) + 5, 85))
    factor = ancho / sum(naturales)
    anchos = [w * factor for w in naturales]
    alineacion = ["R" if columns[j] in measures else "L" for j in range(len(columns))]
    alto = 5.2

    pdf.set_draw_color(*BORDE)
    pdf.set_line_width(0.15)

    def cabecera():
        pdf.set_font("Helvetica", "B", 7.5)
        pdf.set_fill_color(*GRIS_FONDO)
        pdf.set_text_color(*NEGRO)
        for j, cab in enumerate(cabeceras):
            pdf.cell(anchos[j], alto + 0.6, _recortar(pdf, cab, anchos[j]), border=1, align=alineacion[j], fill=True)
        pdf.ln(alto + 0.6)

    cabecera()
    for fila in textos:
        if pdf.get_y() + alto > pdf.h - PIE:
            pdf.add_page()
            cabecera()
        es_total = bool(fila) and fila[0].strip().lower().startswith("total")
        pdf.set_font("Helvetica", "B" if es_total else "", 7.5)
        pdf.set_fill_color(*PIZARRA)
        pdf.set_text_color(*((255, 255, 255) if es_total else NEGRO))
        for j, texto in enumerate(fila):
            pdf.cell(anchos[j], alto, _recortar(pdf, texto, anchos[j]), border=1, align=alineacion[j], fill=es_total)
        pdf.ln(alto)
    pdf.set_text_color(*NEGRO)


def _recortar(pdf: FPDF, texto: str, ancho: float) -> str:
    """El texto, cortado con puntos suspensivos si no cabe en la celda."""
    if pdf.get_string_width(texto) <= ancho - 2:
        return texto
    while texto and pdf.get_string_width(texto + "...") > ancho - 2:
        texto = texto[:-1]
    return texto + "..."
