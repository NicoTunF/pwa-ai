"""Generación de archivos Excel (.xlsx) a partir de tablas del chat."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HEADER_FILL = PatternFill("solid", fgColor="2B2B32")
HEADER_FONT = Font(bold=True, color="FFFFFF")


def build_xlsx(title: str, columns: list[str], rows: list[list], measures: list[str] | None = None,
               info: list[str] | None = None, sheet: str = "Datos") -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet[:31]
    _llenar(ws, title, columns, rows, measures, info)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_xlsx_libro(hojas: list[dict]) -> bytes:
    """Un libro con varias hojas. Cada hoja: {"nombre", "titulo", "columnas", "filas", "info"?, "medidas"?}."""
    wb = Workbook()
    wb.remove(wb.active)
    for h in hojas:
        ws = wb.create_sheet(str(h["nombre"])[:31])
        _llenar(ws, h.get("titulo") or h["nombre"], h["columnas"], h["filas"], h.get("medidas"), h.get("info"))
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _llenar(ws, title: str, columns: list[str], rows: list[list], measures: list[str] | None = None,
            info: list[str] | None = None) -> None:
    """Escribe en la hoja el título, las notas y la tabla, con su formato."""
    measures = set(measures or [])

    # Cabecera: título y filtros, luego una fila en blanco y la tabla
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=14)
    for line in info or []:
        ws.append([line])
        ws.cell(ws.max_row, 1).font = Font(color="6B6B75")
    # La fila en blanco no cuenta en max_row, por eso la posición se calcula aparte
    header_row = 1 + len(info or []) + 2
    ws.append([])
    ws.append(columns)
    for j in range(1, len(columns) + 1):
        cell = ws.cell(header_row, j)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(vertical="center")

    for row in rows:
        ws.append(row)

    # Formato numérico: cantidades con separador de miles, porcentajes con un decimal
    first, last = header_row + 1, ws.max_row
    for j, col in enumerate(columns, start=1):
        if col in measures:
            fmt = "0.0" if "%" in col else "#,##0"
            for i in range(first, last + 1):
                ws.cell(i, j).number_format = fmt

    # Ancho de columnas según el contenido (con tope)
    for j, col in enumerate(columns, start=1):
        sample = [col, *(row[j - 1] for row in rows[:500] if j - 1 < len(row))]
        width = max(len(str(v)) if v is not None else 0 for v in sample)
        ws.column_dimensions[get_column_letter(j)].width = min(max(width + 2, 8), 50)

    ws.freeze_panes = ws.cell(header_row + 1, 1)
    if rows:
        ws.auto_filter.ref = f"A{header_row}:{get_column_letter(len(columns))}{last}"


def build_xlsx_large(title: str, columns: list[str], rows, sheet: str = "Datos") -> bytes:
    """Versión para tablas grandes (miles de filas): modo de solo escritura, sin estilos por celda."""
    from openpyxl.cell import WriteOnlyCell

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(sheet[:31])
    title_cell = WriteOnlyCell(ws, value=title)
    title_cell.font = Font(bold=True, size=14)
    ws.append([title_cell])
    ws.append([])
    header = []
    for col in columns:
        cell = WriteOnlyCell(ws, value=col)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        header.append(cell)
    ws.append(header)
    for row in rows:
        ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
