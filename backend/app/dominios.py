"""Dominios de datos del chat.

Un dominio es un conjunto de datos con sus propias medidas: la recepción (el original, en
`recepcion.py`) y, desde aquí, los que se agreguen (proceso, packing, existencias…). Todos se
consultan con los mismos filtros del chat (planta, productor, especie, variedad, fechas…): cada
dominio dice a qué columna de su vista corresponde cada uno y cuáles no tiene.

Agregar un dominio es declarar un `Dominio` al final de este archivo y sumarlo a `DOMINIOS`.
"""

import re
import time

from app import recepcion as rf

RECEPCION = "recepcion"

# Agrupaciones de tiempo: se ordenan por fecha, no por la medida principal
TIEMPO = ("Fecha", "Semana", "Mes")


class Dominio:
    def __init__(self, *, clave, nombre, vista, fecha, columnas, grupos, conteo, medidas, razones=(),
                 visibles=(), base="", nota_base="", catalogos=(), textos=None, destacadas=(), detalles=(),
                 vista_catalogo=None, cache=False, opcion=""):
        self.opcion = opcion          # sugerencia al motor de la base, al final de cada consulta
        self.vista_catalogo = vista_catalogo or vista  # de dónde se leen los nombres (la vista sin envolver)
        self.cachear = cache          # guardar cada resultado 10 minutos (vistas lentas)
        self._memo: dict = {}
        self.textos = textos or {}    # cómo se redactan sus respuestas de plantilla
        self.destacadas = destacadas  # cifras destacadas: [(etiqueta, medida, unidad, porcentaje que la acompaña)]
        self.detalles = detalles      # las mismas, para la ficha de detalles
        # Columnas de la tabla, en orden: cada porcentaje va junto a los kilos que mide
        self.orden = [conteo[0]]
        for titulo, _ in medidas:
            self.orden += [titulo, *[r[0] for r in razones if r[1] == titulo]]
        self.clave = clave            # como viaja en el contexto del chat
        self.nombre = nombre          # como se nombra en una frase ("proceso")
        self.vista = vista
        self.fecha = fecha            # expresión SQL que entrega la fecha como AAAA-MM-DD
        self.columnas = columnas      # filtro del chat → columna de la vista
        self.grupos = grupos          # desglose → (expresión SQL, título)
        self.conteo = conteo          # (título, expresión SQL): qué se cuenta ("Procesos")
        self.medidas = medidas        # [(título, expresión SQL)]; la primera es la principal
        self.razones = razones        # [(título, numerador, denominador)]: porcentajes calculados aquí
        self.visibles = visibles      # columnas de la tabla que se ven sin pedirlas
        self.base = base              # condición fija ("solo procesos cerrados")
        self.nota_base = nota_base
        self.con_catalogo = catalogos  # filtros cuyos valores se reconocen por nombre
        self._cache: dict = {"at": 0.0, "data": None}

    # ---------- filtros ----------

    def separar(self, filters: dict) -> tuple[dict, list]:
        """Los filtros que este dominio puede aplicar y los nombres de los que no tiene."""
        propios, ajenos = {}, []
        for k, v in filters.items():
            col = k[1:] if k.startswith("!") else k
            if k in ("desde", "hasta") or col in self.columnas:
                propios[k] = v
            elif not k.startswith("_") and v:
                ajenos.append(col)
        return propios, ajenos

    def where(self, filters: dict) -> tuple[str, list]:
        clauses, params = ([self.base] if self.base else []), []
        if filters.get("desde"):
            clauses.append(f"{self.fecha} >= ?")
            params.append(filters["desde"])
        if filters.get("hasta"):
            clauses.append(f"{self.fecha} <= ?")
            params.append(filters["hasta"])
        for clave, col in self.columnas.items():
            valores = rf._lista(filters.get(clave))
            if len(valores) == 1:
                clauses.append(f"{col} = ?")
                params.append(valores[0])
            elif valores:
                clauses.append(f"{col} IN ({', '.join('?' * len(valores))})")
                params.extend(valores)
            fuera = rf._lista(filters.get("!" + clave))
            if fuera:
                clauses.append(f"({col} NOT IN ({', '.join('?' * len(fuera))}) OR {col} IS NULL)")
                params.extend(fuera)
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params

    # ---------- consultas ----------

    def _run(self, sql: str, params=()):
        if not self.cachear:
            return rf.run(sql, params)
        clave = (sql, tuple(params))
        guardado = self._memo.get(clave)
        if guardado and time.time() - guardado[0] < 600:
            rf.anotar_consulta(sql, params, len(guardado[1][1]), 0, guardada=True)
            return guardado[1]
        resultado = rf.run(sql, params)
        if len(self._memo) > 300:
            self._memo.clear()
        self._memo[clave] = (time.time(), resultado)
        return resultado

    def _select(self) -> str:
        partes = [f"{self.conteo[1]} AS [{self.conteo[0]}]"]
        partes += [f"CAST({sql} AS FLOAT) AS [{titulo}]" for titulo, sql in self.medidas]
        return ", ".join(partes)

    def _con_razones(self, valores: dict) -> dict:
        for titulo, num, den in self.razones:
            valores[titulo] = round(100 * (valores.get(num) or 0) / valores[den], 1) if valores.get(den) else None
        return valores

    def resumen(self, filters: dict) -> dict:
        w, params = self.where(filters)
        columns, rows = self._run(
            f"SELECT {self._select()}, MIN({self.fecha}), MAX({self.fecha}), COUNT(DISTINCT {self.fecha}) "
            f"FROM {self.vista}{w}{self.opcion}", params)
        r = rows[0]
        n = len(self.medidas) + 1
        valores = self._con_razones({c: (v or 0) for c, v in zip(columns[:n], r[:n])})
        return {"n": valores[self.conteo[0]], "valores": valores, "desde": r[n], "hasta": r[n + 1], "dias": r[n + 2]}

    def sin_base(self, filters: dict) -> dict | None:
        """Lo que la condición fija deja fuera (por ejemplo, los procesos abiertos), para avisarlo."""
        if not self.base:
            return None
        w, params = self.where(filters)
        w = w.replace(self.base, f"NOT ({self.base})", 1)
        principal = self.medidas[0][1]
        _, rows = self._run(f"SELECT {self.conteo[1]}, CAST({principal} AS FLOAT) FROM {self.vista}{w}{self.opcion}", params)
        return {"n": rows[0][0] or 0, "principal": rows[0][1] or 0}

    def agrupado(self, group: str, filters: dict, limit: int = 50) -> dict:
        expr, title = self.grupos[group]
        w, params = self.where(filters)
        principal = self.medidas[0]
        order = expr if group in TIEMPO else f"{principal[1]} DESC"
        columns, rows = self._run(
            f"SELECT {expr} AS [{title}], {self._select()} FROM {self.vista}{w} GROUP BY {expr} ORDER BY {order}{self.opcion}",
            params)
        total_principal = sum(r[2] or 0 for r in rows)
        enteras = {self.conteo[0], *[m[0] for m in self.medidas]}
        nombres = [title, *self.orden, f"% {principal[0]}"]
        salida = []
        for r in rows:
            r = list(r)  # el resultado puede venir de la caché: no se modifica
            valores = self._con_razones(dict(zip(columns[1:], [v or 0 for v in r[1:]])))
            salida.append([_etiqueta(group, r[0]),
                           *[int(round(valores[c])) if c in enteras else valores[c] for c in self.orden],
                           round(100 * (r[2] or 0) / total_principal, 1) if total_principal else None])
        ocultas = [c for c in nombres[1:-1] if self.visibles and c not in self.visibles]
        return {"columns": nombres, "rows": salida[:limit], "total": len(salida), "measures": nombres[1:],
                "ocultas": ocultas}

    def catalogs(self) -> dict:
        """Valores distintos de los filtros con catálogo, cacheados una hora."""
        if self._cache["data"] and time.time() - self._cache["at"] < 3600:
            return self._cache["data"]
        data = {}
        for clave in self.con_catalogo:
            col = self.columnas[clave]
            _, rows = rf.run(f"SELECT DISTINCT {col} FROM {self.vista_catalogo} WHERE {col} IS NOT NULL AND {col} <> ''",
                             anotar=False)
            data[clave] = [r[0] for r in rows]
        self._cache.update(at=time.time(), data=data)
        return data


def _etiqueta(group: str, valor):
    if valor is None or valor == "":
        return "—"
    if group == "Fecha":
        return rf.fmt_date(str(valor))
    if group == "Mes":
        return f"{rf.MESES[int(valor[5:7]) - 1].capitalize()} {valor[:4]}"
    if group == "Semana":
        return f"Semana {int(valor[6:])} ({valor[:4]})" if valor[6:].isdigit() else "—"
    return valor


# ---------- proceso (cuadratura de procesos) ----------

_FECHA_PROCESO = "CONVERT(char(10), FechaProceso, 23)"

PROCESO = Dominio(
    clave="proceso",
    nombre="proceso",
    vista="dbo.View_cuadratura_proceso_diarioGrupoTuniche",
    fecha=_FECHA_PROCESO,
    # Regla del charter: al productor solo se le muestran procesos cerrados
    base="Estado = 'CERRADO'",
    nota_base="Solo procesos cerrados",
    columnas={
        "Facilitie": "Facility", "NombreGrupoProductor": "NombreGrupoProductor", "Productor": "Productor",
        "NomPredio": "Predio", "CSG": "CSG", "Especie": "Especie", "Variedad": "Variedad",
        "NombreTemporada": "NomTemporada", "Semana": "Semana", "NomCuartel": "NombreCuartel",
        "NomGrupoVariedad": "NomGrupoVariedad",
    },
    catalogos=("Facilitie", "NombreGrupoProductor", "Productor", "NomPredio", "CSG", "Especie", "Variedad",
               "NombreTemporada", "NomCuartel", "NomGrupoVariedad"),
    grupos={
        "Facilitie": ("Facility", "Planta"),
        "GrupoProductor": ("NombreGrupoProductor", "Grupo productor"),
        "Productor": ("Productor", "Productor"),
        "NomPredio": ("Predio", "Huerto"),
        "CSG": ("CSG", "CSG"),
        "Especie": ("Especie", "Especie"),
        "Variedad": ("Variedad", "Variedad"),
        "Cuartel": ("NombreCuartel", "Cuartel"),
        "GrupoVariedad": ("NomGrupoVariedad", "Grupo de variedad"),
        "Linea": ("LineaProceso", "Línea"),
        "Turno": ("JornadaPacking", "Turno"),
        "TipoProceso": ("TipoProceso", "Tipo de proceso"),
        "Fecha": (_FECHA_PROCESO, "Fecha"),
        "Semana": ("CONCAT(YEAR(FechaProceso), '-S', RIGHT('0' + CAST(Semana AS VARCHAR(2)), 2))", "Semana"),
        "Mes": ("CONVERT(char(7), FechaProceso, 23)", "Mes"),
    },
    conteo=("Procesos", "COUNT(DISTINCT CONCAT(CodigoFacility, '-', CodigoTemporada, '-', NumeroProceso))"),
    medidas=[
        ("Kilos", "SUM(KilosProcesados)"),
        ("Kg exportación", "SUM(KilosExportacion)"),
        ("Kg comercial", "SUM(KilosComercial)"),
        ("Kg precalibre", "SUM(KilosPreSobreCalibre)"),
        ("Kg desecho", "SUM(KilosBajasDesecho)"),
        ("Kg merma", "SUM(KilosMerma)"),
        ("Cajas", "SUM(CajasProducidas)"),
        ("Cajas equivalentes", "SUM(CajasEquivalentes)"),
    ],
    razones=[
        ("% Exportación", "Kg exportación", "Kilos"),
        ("% Comercial", "Kg comercial", "Kilos"),
        ("% Precalibre", "Kg precalibre", "Kilos"),
        ("% Desecho", "Kg desecho", "Kilos"),
        ("% Merma", "Kg merma", "Kilos"),
    ],
    visibles=("Procesos", "Kilos", "Kg exportación", "% Exportación", "Kg comercial", "Cajas"),
    destacadas=(
        ("Kilos procesados", "Kilos", "kg", None),
        ("Exportación", "Kg exportación", "kg", "% Exportación"),
        ("Comercial", "Kg comercial", "kg", "% Comercial"),
        ("Cajas producidas", "Cajas", "", None),
    ),
    detalles=(
        ("Precalibre y sobrecalibre", "Kg precalibre", "kg", "% Precalibre"),
        ("Desecho", "Kg desecho", "kg", "% Desecho"),
        ("Merma", "Kg merma", "kg", "% Merma"),
        ("Cajas equivalentes", "Cajas equivalentes", "", None),
    ),
    textos={
        "resumen": "Resumen de proceso",
        "panorama": "Panorama del proceso",
        "medida": "kilos procesados",     # "Kilos procesados por variedad"
        "hecho": "Se procesaron",
        "participio": "procesados",       # "12 variedades suman 1.000 kg procesados"
        "accion": "procesó",              # "Cerezas procesó 1.000 kg"
        "evento": "proceso",              # "días con proceso"
        "sin_datos": "No encontré procesos cerrados con estos filtros.",
        "redaccion": "Son kilos PROCESADOS, no recibidos ni embalados. Exportación, comercial, precalibre, desecho y "
                     "merma son los destinos de esos kilos.",
        "ajenas": r"\b(recibid\w+|recibieron|recibio|embalad\w+|embalaron)\b",
        "fuera": "abiertos sin contar",
    },
)

# ---------- packing (pallets embalados) ----------
#
# La vista trae filas repetidas (en Packing Persica, cientos de veces: solo cambia la hora de carga), así
# que se consulta sin repeticiones. Solo se leen las columnas "Real": las de etiquetado no se muestran.
# Igual que en proceso, quedan fuera los pallets de procesos abiertos.

_PACKING = "dbo.View_Packing_mas_frio_GrupoTuniche"
_COLS_PACKING = (
    "NumeroPallet, TipoProceso, CodTemporada, NomTemporada, Planilla, FechaProceso, Semana, CodFacilitie, NomFacilitie, "
    "NombreProductorReal, NombreGrupoProductor, NomPredioReal, CsgReal, NomEspecieReal, NomVariedadReal, "
    "NomCuartelReal, CodCalibre, NombreGrupoCategoria, NomEmbalaje, Cajas, TotalKilos, CajasEquivalentes")
_FECHA_PACKING = "CONVERT(char(10), FechaProceso, 23)"

PACKING = Dominio(
    clave="packing",
    nombre="packing",
    vista=(f"(SELECT DISTINCT {_COLS_PACKING} FROM {_PACKING} k WHERE Origen = 'Packing' AND NOT EXISTS ("
           f"SELECT 1 FROM {PROCESO.vista} c WHERE c.CodigoFacility = k.CodFacilitie "
           "AND c.CodigoTemporada = k.CodTemporada AND c.NumeroProceso = k.Planilla AND c.Estado = 'ABIERTO')) p"),
    vista_catalogo=_PACKING,
    fecha=_FECHA_PACKING,
    nota_base="Solo procesos cerrados",
    cache=True,  # sin filtro de temporada la consulta tarda un par de segundos
    opcion=" OPTION (HASH GROUP)",  # quitar las repetidas ordenando tardaba 7 s; con tabla hash, 2,4 s
    columnas={
        "Facilitie": "NomFacilitie", "NombreGrupoProductor": "NombreGrupoProductor", "Productor": "NombreProductorReal",
        "NomPredio": "NomPredioReal", "CSG": "CsgReal", "Especie": "NomEspecieReal", "Variedad": "NomVariedadReal",
        "NombreTemporada": "NomTemporada", "Semana": "Semana", "NomCuartel": "NomCuartelReal",
        "Calibre": "CodCalibre", "Categoria": "NombreGrupoCategoria",
    },
    catalogos=("Facilitie", "NomPredio", "Especie", "Variedad", "Calibre", "Categoria"),
    grupos={
        "Facilitie": ("NomFacilitie", "Planta"),
        "GrupoProductor": ("NombreGrupoProductor", "Grupo productor"),
        "Productor": ("NombreProductorReal", "Productor"),
        "NomPredio": ("NomPredioReal", "Huerto"),
        "CSG": ("CsgReal", "CSG"),
        "Especie": ("NomEspecieReal", "Especie"),
        "Variedad": ("NomVariedadReal", "Variedad"),
        "Cuartel": ("NomCuartelReal", "Cuartel"),
        "Calibre": ("CodCalibre", "Calibre"),
        "Categoria": ("NombreGrupoCategoria", "Categoría"),
        "Embalaje": ("NomEmbalaje", "Formato"),
        "TipoProceso": ("TipoProceso", "Tipo de proceso"),
        "Fecha": (_FECHA_PACKING, "Fecha"),
        "Semana": ("CONCAT(YEAR(FechaProceso), '-S', RIGHT('0' + CAST(Semana AS VARCHAR(2)), 2))", "Semana"),
        "Mes": ("CONVERT(char(7), FechaProceso, 23)", "Mes"),
    },
    conteo=("Pallets", "COUNT(DISTINCT NumeroPallet)"),
    medidas=[
        ("Cajas", "SUM(Cajas)"),
        ("Kilos", "SUM(TotalKilos)"),
        ("Cajas equivalentes", "SUM(CajasEquivalentes)"),
    ],
    destacadas=(
        ("Cajas embaladas", "Cajas", "", None),
        ("Kilos embalados", "Kilos", "kg", None),
        ("Cajas equivalentes", "Cajas equivalentes", "", None),
    ),
    textos={
        "resumen": "Resumen de packing",
        "panorama": "Panorama del packing",
        "unidad": "cajas",
        "medida": "cajas embaladas",
        "hecho": "Se embalaron",
        "participio": "embaladas",
        "accion": "embaló",
        "evento": "embalaje",
        "sin_datos": "No encontré pallets embalados con estos filtros.",
        "redaccion": "Son cajas, kilos y pallets EMBALADOS: no digas procesados ni recibidos. Calibre, categoría y "
                     "formato no son variedades.",
        "ajenas": r"\b(procesad\w+|procesaron|recibid\w+|recibieron|recibio)\b",
        "nota": "no cuenta los pallets de procesos abiertos",
    },
)

# ---------- existencia (fruta en las plantas ahora) ----------

_FECHA_EXISTENCIA = "CONVERT(char(10), Fecha, 23)"

EXISTENCIA = Dominio(
    clave="existencia",
    nombre="existencia",
    vista="dbo.View_existencia_consolidado",
    fecha=_FECHA_EXISTENCIA,
    nota_base="Foto del momento",
    columnas={
        "Facilitie": "NomFacilitie", "NombreGrupoProductor": "NombreGrupoProductor", "Productor": "NomProductor",
        "NomPredio": "NomPredio", "CSG": "CSG", "Especie": "NomEspecie", "Variedad": "NomVariedad",
        "NombreTemporada": "NombreTemporada", "Lote": "Lote", "NomCuartel": "NomCuartel",
        "NomGrupoVariedad": "NomGrupoVariedad", "TipoFruta": "TipoFruta", "Origen": "OrigenLote",
    },
    catalogos=("NombreGrupoProductor", "Productor", "NomPredio", "CSG", "Variedad", "TipoFruta"),
    grupos={
        "Facilitie": ("NomFacilitie", "Planta"),
        "GrupoProductor": ("NombreGrupoProductor", "Grupo productor"),
        "Productor": ("NomProductor", "Productor"),
        "NomPredio": ("NomPredio", "Huerto"),
        "CSG": ("CSG", "CSG"),
        "Especie": ("NomEspecie", "Especie"),
        "Variedad": ("NomVariedad", "Variedad"),
        "Lote": ("Lote", "Lote"),
        "Cuartel": ("NomCuartel", "Cuartel"),
        "GrupoVariedad": ("NomGrupoVariedad", "Grupo de variedad"),
        "TipoFruta": ("TipoFruta", "Tipo de fruta"),
        "Origen": ("OrigenLote", "Origen"),
        "Fecha": (_FECHA_EXISTENCIA, "Fecha"),
        "Semana": ("CONCAT(YEAR(Fecha), '-S', RIGHT('0' + CAST(DATEPART(ISO_WEEK, Fecha) AS VARCHAR(2)), 2))", "Semana"),
        "Mes": ("CONVERT(char(7), Fecha, 23)", "Mes"),
    },
    conteo=("Bins", "COUNT(*)"),
    medidas=[
        ("Kilos", "SUM(KilosBin)"),
        ("Envases", "SUM(CantidadEnvasesContenidosBin)"),
    ],
    destacadas=(
        ("Kilos en existencia", "Kilos", "kg", None),
        ("Envases", "Envases", "", None),
    ),
    textos={
        "resumen": "Existencia de fruta",
        "panorama": "Panorama de la existencia",
        "medida": "kilos en existencia",
        "hecho": "Hay",
        "participio": "en existencia",
        "accion": "tiene",
        "evento": "ingreso",
        "sin_datos": "No encontré fruta en existencia con estos filtros.",
        "redaccion": "Es la fruta que HAY hoy en la planta (existencia), no la recibida ni la procesada. EXPORTACION, "
                     "COMERCIAL, PRECALIBRE y BAJA/DESECHO son tipos de fruta, no variedades.",
        "ajenas": r"\b(embalad\w+|embalaron|variedad(es)? (de )?(exportacion|comercial|precalibre|baja))\b",
        "nota": "es lo que hay en las plantas según la última carga; las fechas son las de ingreso de cada bin",
    },
)

# ---------- envases (movimientos de envases con los productores) ----------

_FECHA_ENVASES = "CONVERT(char(10), Fecha, 23)"

ENVASES = Dominio(
    clave="envases",
    nombre="envases",
    vista="dbo.View_envaseGrupoTuniche",
    fecha=_FECHA_ENVASES,
    columnas={
        "Facilitie": "NomFacilitie", "NombreGrupoProductor": "NombreGrupoProductor", "Productor": "Productor",
        # mismo formato que el envase de la recepción ("TOPL0001 TOTE PLASTICO GENERICO")
        "Envase": "CONCAT(CodigoEnvase, ' ', NomEnvase)",
    },
    catalogos=("Envase",),
    grupos={
        "Facilitie": ("NomFacilitie", "Planta"),
        "GrupoProductor": ("NombreGrupoProductor", "Grupo productor"),
        "Productor": ("Productor", "Productor"),
        "Envase": ("NomEnvase", "Envase"),
        "Movimiento": ("DescMovimiento", "Movimiento"),
        "Bodega": ("Bodega", "Bodega"),
        "Fecha": (_FECHA_ENVASES, "Fecha"),
        "Semana": ("CONCAT(YEAR(Fecha), '-S', RIGHT('0' + CAST(DATEPART(ISO_WEEK, Fecha) AS VARCHAR(2)), 2))", "Semana"),
        "Mes": ("CONVERT(char(7), Fecha, 23)", "Mes"),
    },
    conteo=("Movimientos", "COUNT(*)"),
    # TipoMovimiento 1 = despacho de envases (salen de la bodega); 0 = recepción de envases (vuelven)
    medidas=[
        ("Despachados", "SUM(CASE WHEN TipoMovimiento = 1 THEN CantidadTotal ELSE 0 END)"),
        ("Devueltos", "SUM(CASE WHEN TipoMovimiento = 0 THEN CantidadTotal ELSE 0 END)"),
        ("Saldo", "SUM(CASE WHEN TipoMovimiento = 1 THEN CantidadTotal ELSE -CantidadTotal END)"),
    ],
    destacadas=(
        ("Envases despachados", "Despachados", "", None),
        ("Envases devueltos", "Devueltos", "", None),
        ("Saldo (despachados menos devueltos)", "Saldo", "", None),
    ),
    textos={
        "resumen": "Cuenta de envases",
        "panorama": "Panorama de envases",
        "unidad": "envases",
        "medida": "envases despachados",
        "hecho": "Se despacharon",
        "participio": "despachados",
        "accion": "recibió",
        "evento": "movimiento de envases",
        "sin_datos": "No encontré movimientos de envases con estos filtros.",
        "plantilla": True,  # sin redacción del modelo: confundía el saldo con lo despachado
    },
)

DOMINIOS = {d.clave: d for d in (PROCESO, PACKING, EXISTENCIA, ENVASES)}

# Filtros que solo existen fuera de la recepción
FILTROS_PROPIOS = {"Calibre": "Calibre", "Categoria": "Categoría", "Origen": "Origen"}
# Desgloses que solo existen fuera de la recepción: nombrarlos ya dice de qué dominio se habla
GRUPOS_PROPIOS = {"Linea": "proceso", "Turno": "proceso", "Calibre": "packing", "Categoria": "packing",
                  "Embalaje": "packing", "Movimiento": "envases", "Bodega": "envases", "Origen": "existencia"}


# ---------- de qué dominio habla una pregunta ----------

PROCESO_RE = re.compile(
    r"\b(proces(o|os|ad\w+|aron|amos|ar|a)|rendimiento\w*|exportable|mermas?|desechos?|descartes?|cuadratura"
    r"|cajas (producidas|equivalentes|hechas)|cajas? por (bin|envase)|cuantas cajas|produ(jo|jeron|cid\w+|ccion|cen|ce)"
    r"|pre ?calibre|sobre ?calibre|por lineas?|lineas de (proceso|packing)|por turnos?|turnos|por jornada)\b")
PACKING_RE = re.compile(
    r"\b(calibres?|categorias?|cat ?[12]|embalajes?|embalad\w+|embalaron|formatos?|pallets?|producto terminado"
    r"|tipos? de caja)\b")
EXISTENCIA_RE = re.compile(
    r"\b(existencias?|stock|inventario|en camaras?|en frio|sin procesar|por procesar|pendientes? de proces\w+"
    r"|qued\w+ (por|sin) proces\w+)\b")
# Envases: hace falta nombrar el envase y, además, un movimiento ("totes despachados", "saldo de envases")
ENVASE_RE = re.compile(r"\b(envases?|totes?|bins?|esponjas?|tarjas?|smart ?picks?)\b")
MOVIMIENTO_RE = re.compile(
    r"\b(despach\w+|devuel\w+|devolu\w+|devolv\w+|saldos?|cuenta corriente|movimientos?|debe|deben|debo|debemos"
    r"|adeud\w+|en poder|prestad\w+|bodegas?)\b")
RECEPCION_RE = re.compile(
    r"\b(recib\w+|recepcion\w*|planillas?|plantillas?|bins?|transportistas?|traslad\w+|guias?|totes?|entreg\w+"
    r"|lleg\w+|ingres\w+)\b")
# "recepción fruta a proceso" es un tipo de recepción, no una pregunta de proceso
A_PROCESO_RE = re.compile(r"\b(fruta )?a proceso\b")


def _por_palabras(t: str):
    """(dominio, posición de la palabra que lo delata), sin mirar la recepción ni el chat anterior."""
    if ENVASE_RE.search(t) and MOVIMIENTO_RE.search(t):
        return ENVASES, -1
    m = EXISTENCIA_RE.search(t)
    if m:
        return EXISTENCIA, -1
    m = PACKING_RE.search(t)
    if m:
        return PACKING, m.start()
    m = PROCESO_RE.search(A_PROCESO_RE.sub(lambda x: " " * len(x[0]), t))
    return (PROCESO, m.start()) if m else (None, None)


def nombrado(t: str) -> bool:
    """¿La pregunta nombra con sus palabras un dominio distinto de la recepción?"""
    return _por_palabras(t)[0] is not None


def detectar(t: str, context: dict) -> Dominio | None:
    """El dominio de la pregunta (texto ya normalizado), o None si es recepción. Sin palabras que lo
    digan, sigue el del chat: "¿y por variedad?" después de una consulta de proceso es de proceso."""
    dom, pos = _por_palabras(t)
    recepcion = RECEPCION_RE.search(t)
    if dom and (pos < 0 or not recepcion):
        return dom  # envases y existencia mandan aunque la pregunta diga "recibidos" o "bins"
    if recepcion and not dom:
        return None
    if dom and recepcion:
        # Nombra las dos cosas: manda la que va primero ("kilos procesados de lo recibido en diciembre")
        return dom if pos < recepcion.start() else None
    return DOMINIOS.get(context.get("_dominio"))


def catalogos(dom: Dominio | None) -> dict:
    """Los nombres que se reconocen en una pregunta: los de recepción más los propios del dominio."""
    base = rf.catalogs()
    if not dom:
        return base
    cats = {k: (list(v) if isinstance(v, list) else v) for k, v in base.items()}
    for clave, valores in dom.catalogs().items():
        vistos = {str(v).upper() for v in cats.get(clave) or []}
        cats[clave] = [*(cats.get(clave) or []), *[v for v in valores if str(v).upper() not in vistos]]
    return cats
