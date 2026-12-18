<script setup lang="ts">
// Gráfico de la tabla de una respuesta. Se dibuja con las mismas filas que la tabla (no hay otra consulta):
//   barras    ranking (productores, variedades…): barras horizontales en una sola tinta, cifra y % al lado
//   linea     por día, semana o mes: línea con área suave y lectura flotante sobre el punto
//   comparar  "cerezas vs ciruelas": dos barras de la medida pedida
//   pares     "cerezas vs ciruelas por productor": dos barras por fila, una por lado, con leyenda
//   multiples "los 10 lotes de cada productor": un bloque de barras por grupo, todos con la misma escala
//   torta     si se pide: dona con el total al centro; tortas = una por grupo. Hasta 8 porciones (el resto,
//             "Otros"): son los colores que se distinguen entre sí, también con daltonismo.
import type { TableData, ChartSpec } from '~/composables/useChats'

const props = defineProps<{ table: TableData, spec: ChartSpec }>()

const MAX_BARRAS = 20
const MAX_PORCIONES = 8

const fmt = (n: number) => Math.round(n).toLocaleString('es-CL')
const num = (v: unknown) => (typeof v === 'number' ? v : Number(v) || 0)
const pctTxt = (v: number) => v.toLocaleString('es-CL', { maximumFractionDigits: 1 })
// Un valor que existe pero redondea a 0 % se muestra como "<0,1 %" ("0 %" parece que no hubo nada)
const pctVer = (pct: number, valor: number) => (valor > 0 && pct < 0.05 ? '<0,1 %' : `${pctTxt(pct)} %`)

const col = (name: string) => props.table.columns.indexOf(name)
const iMedida = computed(() => Math.max(col(props.spec.medida), 0))
// El porcentaje solo acompaña a los kilos (es "% Kilos" o "% del grupo")
const iPct = computed(() => (props.spec.medida === 'Kilos' ? Math.max(col('% Kilos'), col('% del grupo')) : -1))
// "Kilos" → kg; "CEREZAS (kg)" → kg; "Bins" → bins
const unidad = computed(() => {
  const m = /\(([^)]+)\)\s*$/.exec(props.spec.medida)
  return m ? m[1] : props.spec.medida === 'Kilos' ? 'kg' : props.spec.medida.toLowerCase()
})
const titulo = computed(() => (props.spec.tipo === 'pares' ? 'Comparación' : props.spec.medida.replace(/\s*\([^)]*\)\s*$/, '')))

interface Barra { etiqueta: string, valor: number, pct?: number, fila?: unknown[] }

function barrasDe(filas: unknown[][], iEtiqueta: number): Barra[] {
  return filas.map(f => ({
    etiqueta: String(f[iEtiqueta] ?? '—'),
    valor: num(f[iMedida.value]),
    pct: iPct.value >= 0 ? num(f[iPct.value]) : undefined,
    fila: f
  }))
}

// ---------- barras ----------
const barras = computed<Barra[]>(() => {
  if (props.spec.tipo === 'comparar') {
    const fila = props.table.rows.find(f => f[0] === props.spec.medida) || props.table.rows[0] || []
    return [1, 2].map(i => ({ etiqueta: props.table.columns[i], valor: num(fila[i]) }))
  }
  return barrasDe(props.table.rows.slice(0, MAX_BARRAS), 0)
})
const ocultas = computed(() => (props.spec.tipo === 'barras' ? Math.max(props.table.rows.length - MAX_BARRAS, 0) : 0))

// Un bloque por grupo (barras o tortas), en el orden en que vienen los grupos
const bloques = computed(() => {
  if (props.spec.tipo !== 'multiples' && props.spec.tipo !== 'tortas') return []
  const grupos = new Map<string, unknown[][]>()
  for (const f of props.table.rows) {
    const k = String(f[0])
    grupos.set(k, [...(grupos.get(k) || []), f])
  }
  return [...grupos.entries()].map(([nombre, filas]) => ({ nombre, barras: barrasDe(filas, 1) }))
})

const lados = computed(() => [1, 2].map(i => String(props.table.columns[i] ?? '').replace(/\s*\([^)]*\)\s*$/, '')))
const pares = computed(() => (props.spec.tipo !== 'pares' ? [] : props.table.rows.slice(0, MAX_BARRAS).map(f => ({
  etiqueta: String(f[0] ?? '—'), a: num(f[1]), b: num(f[2])
}))))

const maximo = computed(() => {
  if (props.spec.tipo === 'pares') return Math.max(...pares.value.flatMap(p => [p.a, p.b]), 1)
  const todos = props.spec.tipo === 'multiples' ? bloques.value.flatMap(b => b.barras) : barras.value
  return Math.max(...todos.map(b => b.valor), 1)
})
const ancho = (v: number) => `${Math.max((v / maximo.value) * 100, v > 0 ? 0.6 : 0)}%`

// Las otras medidas de la fila, al pasar el mouse por una barra
const detalle = ref('')
function verDetalle(b: Barra | null) {
  if (!b?.fila) {
    detalle.value = ''
    return
  }
  const partes = [b.etiqueta]
  for (const m of ['Kilos', 'Bins', 'Planillas', 'Envases']) {
    const i = col(m)
    if (i >= 0) partes.push(`${fmt(num(b.fila[i]))} ${m === 'Kilos' ? 'kg' : m.toLowerCase()}`)
  }
  detalle.value = partes.join(' · ')
}

// El total de la medida en la cabecera (no en las comparaciones ni en %)
const totalGeneral = computed(() => {
  if (!['barras', 'linea'].includes(props.spec.tipo) || props.spec.medida.includes('%')) return ''
  const t = props.table.rows.reduce((s, f) => s + num(f[iMedida.value]), 0)
  return `${fmt(t)} ${unidad.value}`
})

// ---------- torta (dona) ----------
interface Porcion { etiqueta: string, valor: number, color: number }
function porcionesDe(items: Barra[]): Porcion[] {
  const orden = [...items].filter(b => b.valor > 0).sort((a, b) => b.valor - a.valor)
  if (orden.length <= MAX_PORCIONES) return orden.map((b, i) => ({ etiqueta: b.etiqueta, valor: b.valor, color: i + 1 }))
  const resto = orden.slice(MAX_PORCIONES - 1)
  return [...orden.slice(0, MAX_PORCIONES - 1).map((b, i) => ({ etiqueta: b.etiqueta, valor: b.valor, color: i + 1 })),
    { etiqueta: `Otros (${resto.length})`, valor: resto.reduce((s, b) => s + b.valor, 0), color: 0 }]
}
const tortas = computed(() => {
  if (props.spec.tipo === 'tortas') return bloques.value.map(b => ({ nombre: b.nombre, porciones: porcionesDe(b.barras) }))
  if (props.spec.tipo !== 'torta') return []
  if (props.table.columns[0] === 'Métrica') {
    const fila = props.table.rows.find(f => f[0] === props.spec.medida) || props.table.rows[0] || []
    return [{ nombre: '', porciones: porcionesDe([1, 2].map(i => ({ etiqueta: props.table.columns[i], valor: num(fila[i]) }))) }]
  }
  return [{ nombre: '', porciones: porcionesDe(barrasDe(props.table.rows, 0)) }]
})
// Anillo grueso con extremos redondeados y una separación entre porciones
const R = computed(() => (props.spec.tipo === 'tortas' ? 60 : 88))
const GROSOR = computed(() => (props.spec.tipo === 'tortas' ? 16 : 22))
const LADO = computed(() => 2 * R.value + GROSOR.value + 8)
const SEPARACION = 3
const totalDe = (ps: Porcion[]) => ps.reduce((s, p) => s + p.valor, 0) || 1
// El total al centro: en toneladas si son kilos (como en la portada), si no la cifra con su unidad
const totalCentro = (v: number) => (unidad.value === 'kg' && v >= 10000
  ? `${fmt(v / 1000)} t` : `${fmt(v)} ${unidad.value}`)
const pctDe = (p: Porcion, ps: Porcion[]) => pctVer((p.valor / totalDe(ps)) * 100, p.valor)
// Cada porción es un trazo sobre el círculo: dash = su largo; el redondeo de los extremos se descuenta del
// largo para que no se coma la separación. Las porciones muy chicas van sin redondeo (si no, se verían más grandes).
function segmento(ps: Porcion[], i: number) {
  const C = 2 * Math.PI * R.value
  const total = totalDe(ps)
  const ini = (ps.slice(0, i).reduce((s, p) => s + p.valor, 0) / total) * C
  const largo = (ps[i].valor / total) * C
  if (ps.length === 1) return { dash: `${C} ${C}`, offset: 0, cap: 'butt' }
  const redondo = largo > GROSOR.value + SEPARACION + 2
  const recorte = redondo ? GROSOR.value + SEPARACION : SEPARACION
  return { dash: `${Math.max(largo - recorte, 0.5)} ${C}`, offset: -(ini + recorte / 2), cap: redondo ? 'round' : 'butt' }
}
// La porción bajo el mouse, por torta (el centro de la dona la muestra)
const activa = ref<{ torta: number, porcion: number } | null>(null)
const esActiva = (t: number, p: number) => activa.value?.torta === t && activa.value?.porcion === p
const apagada = (t: number, p: number) => activa.value?.torta === t && activa.value?.porcion !== p

// ---------- línea (tiempo) ----------
const caja = ref<HTMLElement>()
const anchoCaja = ref(600)
let observador: ResizeObserver | undefined
onMounted(() => {
  if (!caja.value) return
  observador = new ResizeObserver(e => { anchoCaja.value = Math.max(e[0].contentRect.width, 240) })
  observador.observe(caja.value)
})
onBeforeUnmount(() => observador?.disconnect())

const ALTO = 240
const M = { izq: 56, der: 12, arr: 16, aba: 28 }
const gid = `area-${Math.random().toString(36).slice(2, 8)}`
const puntos = computed(() => props.table.rows.map(f => ({ etiqueta: String(f[0]), valor: num(f[iMedida.value]), fila: f })))
// Escala "bonita": 4 o 5 marcas redondas
const marcasY = computed(() => {
  const max = Math.max(...puntos.value.map(p => p.valor), 1)
  const paso0 = max / 4
  const mag = 10 ** Math.floor(Math.log10(paso0))
  const paso = [1, 2, 2.5, 5, 10].map(k => k * mag).find(p => p >= paso0) || paso0
  const out = []
  for (let v = 0; v <= max + paso * 0.001; v += paso) out.push(v)
  if (out[out.length - 1] < max) out.push(out[out.length - 1] + paso)
  return out
})
const techo = computed(() => marcasY.value[marcasY.value.length - 1] || 1)
// Por día, cada punto va en su fecha real: los días sin recepción (fines de semana) no se acortan
const fechas = computed(() => {
  const t = puntos.value.map((p) => {
    const m = /^(\d{2})-(\d{2})-(\d{4})$/.exec(p.etiqueta)
    return m ? Date.UTC(+m[3], +m[2] - 1, +m[1]) : NaN
  })
  return t.every(v => !Number.isNaN(v)) && t.length > 1 ? t : null
})
const x = (i: number) => {
  const util = anchoCaja.value - M.izq - M.der
  const f = fechas.value
  if (f) return M.izq + ((f[i] - f[0]) / Math.max(f[f.length - 1] - f[0], 1)) * util
  return M.izq + (puntos.value.length <= 1 ? util / 2 : (i * util) / (puntos.value.length - 1))
}
const y = (v: number) => M.arr + (1 - v / techo.value) * (ALTO - M.arr - M.aba)
// Curva suave "monótona" (Fritsch–Carlson): pasa por cada punto y nunca sube o baja más allá de ellos, así no
// dibuja picos que los datos no tienen (las curvas comunes sí)
const camino = computed(() => {
  const P = puntos.value.map((p, i) => [x(i), y(p.valor)])
  if (P.length < 3) return P.map((q, i) => `${i ? 'L' : 'M'}${q[0].toFixed(1)},${q[1].toFixed(1)}`).join(' ')
  const n = P.length
  const d = P.slice(0, -1).map((q, i) => (P[i + 1][1] - q[1]) / Math.max(P[i + 1][0] - q[0], 1e-6))
  const m = P.map((_, i) => (i === 0 ? d[0] : i === n - 1 ? d[n - 2] : d[i - 1] * d[i] <= 0 ? 0 : (d[i - 1] + d[i]) / 2))
  for (let i = 0; i < n - 1; i++) {
    if (d[i] === 0) { m[i] = 0; m[i + 1] = 0; continue }
    const a = m[i] / d[i], b = m[i + 1] / d[i], h = a * a + b * b
    if (h > 9) { const k = 3 / Math.sqrt(h); m[i] = k * a * d[i]; m[i + 1] = k * b * d[i] }
  }
  let out = `M${P[0][0].toFixed(1)},${P[0][1].toFixed(1)}`
  for (let i = 0; i < n - 1; i++) {
    const dx = (P[i + 1][0] - P[i][0]) / 3
    out += ` C${(P[i][0] + dx).toFixed(1)},${(P[i][1] + m[i] * dx).toFixed(1)} ${(P[i + 1][0] - dx).toFixed(1)},${(P[i + 1][1] - m[i + 1] * dx).toFixed(1)} ${P[i + 1][0].toFixed(1)},${P[i + 1][1].toFixed(1)}`
  }
  return out
})
const area = computed(() => puntos.value.length
  ? `${camino.value} L${x(puntos.value.length - 1).toFixed(1)},${y(0)} L${x(0).toFixed(1)},${y(0)} Z` : '')
const marcasX = computed(() => {
  const n = puntos.value.length
  if (n <= 6) return puntos.value.map((_, i) => i)
  return [0, Math.round((n - 1) / 3), Math.round((2 * (n - 1)) / 3), n - 1]
})
const corto = (v: number) => (v >= 1e6 ? `${(v / 1e6).toLocaleString('es-CL', { maximumFractionDigits: 1 })} M`
  : v >= 1e3 ? `${(v / 1e3).toLocaleString('es-CL', { maximumFractionDigits: 0 })} mil` : fmt(v))

const sobre = ref(-1)
function mover(e: MouseEvent | TouchEvent) {
  const svg = (e.currentTarget as SVGElement).getBoundingClientRect()
  const cx = ((('touches' in e ? e.touches[0]?.clientX : e.clientX) ?? 0) - svg.left)
  let i = 0
  puntos.value.forEach((_, j) => { if (Math.abs(x(j) - cx) < Math.abs(x(i) - cx)) i = j })
  sobre.value = i
}
const tooltip = computed(() => {
  const i = sobre.value
  if (i < 0) return null
  const p = puntos.value[i]
  const otras = ['Bins', 'Planillas'].filter(m => m !== props.spec.medida && col(m) >= 0)
    .map(m => `${fmt(num(p.fila[col(m)]))} ${m.toLowerCase()}`)
  // Pegado al punto, sin salirse por los bordes
  const izq = Math.min(Math.max(x(i), 70), anchoCaja.value - 70)
  return { etiqueta: p.etiqueta, medida: titulo.value, valor: `${fmt(p.valor)} ${unidad.value}`, otras: otras.join(' · '), izq, arriba: y(p.valor) }
})
</script>

<template>
  <div ref="caja" class="chart" :aria-label="`Gráfico de ${titulo.toLowerCase()}`">
    <header class="cabeza">
      <span class="medida">{{ titulo }} <small>({{ unidad }})</small></span>
      <span v-if="totalGeneral" class="total">Total <strong>{{ totalGeneral }}</strong></span>
      <span v-if="spec.tipo === 'pares'" class="leyenda">
        <span><i class="muestra a" />{{ lados[0] }}</span>
        <span><i class="muestra b" />{{ lados[1] }}</span>
      </span>
    </header>

    <!-- Línea: tiempo -->
    <div v-if="spec.tipo === 'linea'" class="linea-caja">
      <svg :width="anchoCaja" :height="ALTO" role="img"
           @mousemove="mover" @mouseleave="sobre = -1" @touchstart.passive="mover" @touchmove.passive="mover">
        <defs>
          <linearGradient :id="gid" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stop-color="var(--viz-1)" stop-opacity="0.32" />
            <stop offset="1" stop-color="var(--viz-1)" stop-opacity="0" />
          </linearGradient>
        </defs>
        <g class="grid">
          <g v-for="v in marcasY" :key="v">
            <line :x1="M.izq" :x2="anchoCaja - M.der" :y1="y(v)" :y2="y(v)" :class="{ base: v === 0 }" />
            <text :x="M.izq - 10" :y="y(v)" text-anchor="end" dominant-baseline="middle">{{ corto(v) }}</text>
          </g>
          <text v-for="i in marcasX" :key="`x${i}`" :x="x(i)" :y="ALTO - 6"
                :text-anchor="i === 0 ? 'start' : i === puntos.length - 1 ? 'end' : 'middle'">{{ puntos[i]?.etiqueta }}</text>
        </g>
        <path :key="area" class="area" :d="area" :fill="`url(#${gid})`" />
        <path :key="camino" class="trazo" :d="camino" pathLength="1" />
        <g v-if="sobre >= 0" class="lectura" :style="{ transform: `translateX(${x(sobre)}px)` }">
          <line class="cruz" x1="0" x2="0" :y1="M.arr" :y2="ALTO - M.aba" />
          <circle class="halo" cx="0" :cy="y(puntos[sobre].valor)" r="11" />
          <circle class="punto" cx="0" :cy="y(puntos[sobre].valor)" r="5" />
        </g>
      </svg>
      <div v-if="tooltip" class="tooltip" :style="{ left: `${tooltip.izq}px`, top: `${tooltip.arriba}px` }">
        <span class="t-etiqueta">{{ tooltip.etiqueta }}</span>
        <span class="t-fila"><i class="t-punto" />{{ tooltip.medida }}<strong>{{ tooltip.valor }}</strong></span>
        <span v-if="tooltip.otras" class="t-otras">{{ tooltip.otras }}</span>
      </div>
    </div>

    <!-- Torta: dona con el total (o la porción bajo el mouse) al centro -->
    <div v-else-if="spec.tipo === 'torta' || spec.tipo === 'tortas'" class="tortas" :class="{ varias: spec.tipo === 'tortas' }">
      <section v-for="(tt, t) in tortas" :key="tt.nombre || t" class="torta" :style="{ '--i': t }">
        <h4 v-if="tt.nombre" :title="tt.nombre">{{ tt.nombre }}</h4>
        <div class="torta-cuerpo">
          <div class="dona" :style="{ width: `${LADO}px`, height: `${LADO}px` }">
            <svg :width="LADO" :height="LADO" role="img">
              <circle class="anillo" :cx="LADO / 2" :cy="LADO / 2" :r="R" :stroke-width="GROSOR" />
              <g :transform="`rotate(-90 ${LADO / 2} ${LADO / 2})`">
                <circle v-for="(p, i) in tt.porciones" :key="i" :cx="LADO / 2" :cy="LADO / 2" :r="R"
                        :class="['segmento', `t${p.color}`, { apagada: apagada(t, i) }]"
                        :stroke-width="esActiva(t, i) ? GROSOR + 4 : GROSOR"
                        :stroke-dasharray="segmento(tt.porciones, i).dash"
                        :stroke-dashoffset="segmento(tt.porciones, i).offset"
                        :stroke-linecap="segmento(tt.porciones, i).cap"
                        @mouseenter="activa = { torta: t, porcion: i }" @mouseleave="activa = null" />
              </g>
            </svg>
            <div class="centro">
              <!-- Con clave: al pasar de una porción a otra el texto se renueva con un fundido -->
              <div v-if="activa?.torta === t && tt.porciones[activa.porcion]" :key="`p${activa.porcion}`" class="centro-txt">
                <strong>{{ pctDe(tt.porciones[activa.porcion], tt.porciones) }}</strong>
                <span>{{ tt.porciones[activa.porcion].etiqueta }}</span>
              </div>
              <div v-else key="total" class="centro-txt">
                <span class="c-titulo">Total</span>
                <strong>{{ totalCentro(totalDe(tt.porciones)) }}</strong>
              </div>
            </div>
          </div>
          <ul class="leyenda-torta">
            <li v-for="(p, i) in tt.porciones" :key="i" tabindex="0" :style="{ '--i': i + 2 }"
                :class="{ apagada: apagada(t, i), activa: esActiva(t, i) }"
                @mouseenter="activa = { torta: t, porcion: i }" @mouseleave="activa = null"
                @focus="activa = { torta: t, porcion: i }" @blur="activa = null">
              <i :class="['punto-leyenda', `s${p.color}`]" />
              <span class="nombre" :title="p.etiqueta">{{ p.etiqueta }}</span>
              <span class="cifra">{{ fmt(p.valor) }}</span>
              <span class="pct">{{ pctDe(p, tt.porciones) }}</span>
            </li>
          </ul>
        </div>
      </section>
    </div>

    <!-- Dos lados por fila -->
    <div v-else-if="spec.tipo === 'pares'" class="lista" :class="{ larga: pares.length > 8 }">
      <div v-for="(p, i) in pares" :key="i" class="item" :style="{ '--i': i }">
        <div class="item-linea">
          <span class="etiqueta" :title="p.etiqueta">{{ p.etiqueta }}</span>
          <span class="valor par"><i class="muestra a" />{{ fmt(p.a) }}<i class="muestra b" />{{ fmt(p.b) }}</span>
        </div>
        <span class="riel"><span class="barra a" :style="{ width: ancho(p.a) }" /></span>
        <span class="riel"><span class="barra b" :style="{ width: ancho(p.b) }" /></span>
      </div>
    </div>

    <!-- Un bloque de barras por grupo -->
    <div v-else-if="spec.tipo === 'multiples'" class="bloques">
      <section v-for="(b, bi) in bloques" :key="b.nombre" class="bloque" :style="{ '--i': bi }">
        <h4 :title="b.nombre">{{ b.nombre }}</h4>
        <div class="lista">
          <div v-for="(barra, i) in b.barras" :key="i" class="item" :style="{ '--j': i }"
               @mouseenter="verDetalle(barra)" @mouseleave="verDetalle(null)">
            <div class="item-linea">
              <span class="etiqueta" :title="barra.etiqueta">{{ barra.etiqueta }}</span>
              <span class="valor">{{ fmt(barra.valor) }}<small v-if="barra.pct !== undefined">{{ pctVer(barra.pct, barra.valor) }}</small></span>
            </div>
            <span class="riel"><span class="barra" :style="{ width: ancho(barra.valor) }" /></span>
          </div>
        </div>
      </section>
    </div>

    <!-- Barras: ranking o comparación -->
    <div v-else class="lista" :class="{ larga: barras.length > 8 }">
      <div v-for="(barra, i) in barras" :key="i" class="item" :style="{ '--i': i }"
           @mouseenter="verDetalle(barra)" @mouseleave="verDetalle(null)">
        <div class="item-linea">
          <span class="etiqueta" :title="barra.etiqueta"><em v-if="spec.tipo === 'barras'" class="puesto">{{ i + 1 }}</em>{{ barra.etiqueta }}</span>
          <span class="valor">{{ fmt(barra.valor) }}<small v-if="barra.pct !== undefined">{{ pctVer(barra.pct, barra.valor) }}</small></span>
        </div>
        <span class="riel"><span class="barra" :style="{ width: ancho(barra.valor) }" /></span>
      </div>
    </div>

    <footer v-if="detalle || ocultas || spec.tipo === 'tortas'" class="pie">
      <span v-if="detalle" class="detalle">{{ detalle }}</span>
      <span v-else-if="ocultas">Se muestran las {{ MAX_BARRAS }} primeras · {{ ocultas }} más en la tabla</span>
      <span v-else>En cada torta, el % es sobre lo que muestra; en la tabla, sobre el total del grupo</span>
    </footer>
  </div>
</template>

<style scoped>
/* Colores: una tinta (azul) para barras y línea; dos para los pares; 8 en orden fijo para la torta y gris para
   "Otros". Todos validados contra la superficie de cada tema (scripts/validate_palette.js de la guía) */
.chart {
  --viz-1: var(--tuniche-verde, #46a94c);
  --viz-2: #3987e5;
  --c1: #3987e5; --c2: #d95926; --c3: #199e70; --c4: #c98500;
  --c5: #d55181; --c6: #0ca30c; --c7: #9085e9; --c8: #e66767; --c0: #74747e;
  --pista: color-mix(in srgb, var(--text) 6%, transparent);
  position: relative;
  box-sizing: border-box;
  width: 100%;
  max-width: 100%;
  padding: 6px 0 4px;
  font-size: 13px;
  color: var(--text-2);
}

:global(:root[data-theme="light"]) .chart {
  --viz-1: var(--tuniche-verde, #46a94c);
  --viz-2: #2a78d6;
  --c1: #2a78d6; --c2: #eb6834; --c3: #1baf7a; --c4: #eda100;
  --c5: #e87ba4; --c6: #008300; --c7: #6250d6; --c8: #e34948; --c0: #a3a3ad;
}

.s0 { fill: var(--c0); background: var(--c0); }
.s1 { fill: var(--c1); background: var(--c1); }
.s2 { fill: var(--c2); background: var(--c2); }
.s3 { fill: var(--c3); background: var(--c3); }
.s4 { fill: var(--c4); background: var(--c4); }
.s5 { fill: var(--c5); background: var(--c5); }
.s6 { fill: var(--c6); background: var(--c6); }
.s7 { fill: var(--c7); background: var(--c7); }
.s8 { fill: var(--c8); background: var(--c8); }

/* ---------- cabecera ---------- */
.cabeza {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 16px;
  margin: 0 0 14px;
}

.cabeza .medida {
  margin-right: auto;
}

.total {
  font-size: 12.5px;
  color: var(--muted);
}

.total strong {
  margin-left: 4px;
  color: var(--text);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.medida {
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--muted);
}

.medida small {
  font-weight: 400;
  text-transform: none;
}

.nota {
  font-size: 12px;
  color: var(--muted);
}

.leyenda {
  display: flex;
  gap: 14px;
  font-size: 12.5px;
  color: var(--text-2);
}

.leyenda span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.muestra {
  display: inline-block;
  flex: none;
  width: 8px;
  height: 8px;
  border-radius: 50%;
}

.muestra.a { background: var(--viz-1); }
.muestra.b { background: var(--viz-2); }

/* ---------- barras: una grilla común, así nombres, barras y cifras quedan alineados ---------- */
.barras {
  display: grid;
  grid-template-columns: minmax(0, max-content) minmax(80px, 1fr) max-content;
  column-gap: 14px;
  row-gap: 7px;
  align-items: center;
}

.fila {
  display: contents;
}

.etiqueta {
  max-width: 260px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-2);
  transition: color 0.15s;
}

.fila:hover .etiqueta {
  color: var(--text);
}

.pista {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

/* La pista de fondo muestra la escala completa; la barra parte de la base con el extremo redondeado */
.riel {
  display: block;
  height: 12px;
  border-radius: 4px;
  background: var(--pista);
}

.pista.doble .riel {
  height: 8px;
}

.barra {
  display: block;
  height: 100%;
  background: var(--viz-1);
  border-radius: 0 4px 4px 0;
  transition: filter 0.15s;
}

.barra.a { background: var(--viz-1); }
.barra.b { background: var(--viz-2); }

.fila:hover .barra {
  filter: brightness(1.15);
}

.valor {
  color: var(--text);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  text-align: right;
  white-space: nowrap;
}

.valor small {
  display: inline-block;
  min-width: 44px;
  margin-left: 8px;
  font-weight: 400;
  color: var(--muted);
}

.valor.doble {
  display: flex;
  flex-direction: column;
  gap: 1px;
  font-size: 12px;
  line-height: 1.15;
}

.bloques {
  display: grid;
  gap: 18px;
}

.bloque h4,
.torta h4 {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pie {
  margin: 14px 0 0;
  padding: 0;
  font-size: 12px;
  color: var(--muted);
}

.detalle {
  color: var(--text-2);
}

/* ---------- línea ---------- */
.linea-caja {
  position: relative;
}

svg {
  display: block;
  overflow: visible;
}

.linea-caja svg {
  touch-action: pan-y;
}

.grid line {
  stroke: var(--border);
  stroke-width: 1;
  stroke-dasharray: 2 4;
}

.grid line.base {
  stroke-dasharray: none;
}

.grid text {
  fill: var(--muted);
  font-size: 11px;
}

.trazo {
  fill: none;
  stroke: var(--viz-1);
  stroke-width: 2;
  stroke-linejoin: round;
  stroke-linecap: round;
}

.cruz {
  stroke: var(--border-focus);
  stroke-width: 1;
}

.punto {
  fill: var(--viz-1);
  stroke: var(--bg);
  stroke-width: 2;
}

.tooltip {
  position: absolute;
  transform: translate(-50%, calc(-100% - 12px));
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 7px 10px;
  border: 1px solid var(--border-2);
  border-radius: 8px;
  background: var(--panel);
  box-shadow: 0 8px 24px rgb(0 0 0 / 18%);
  pointer-events: none;
  white-space: nowrap;
  font-size: 12px;
}

.tooltip strong {
  color: var(--text);
  font-size: 13.5px;
  font-variant-numeric: tabular-nums;
}

.t-etiqueta,
.t-otras {
  color: var(--muted);
}

/* ---------- torta (dona) ---------- */
.tortas {
  display: grid;
  gap: 22px;
}

.tortas.varias {
  grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
}

.torta-cuerpo {
  display: flex;
  align-items: center;
  gap: 28px;
  flex-wrap: wrap;
}

.dona {
  position: relative;
  flex: none;
}

.tajada {
  stroke: var(--panel-2);
  stroke-width: 2;
  stroke-linejoin: round;
  transition: opacity 0.15s;
  cursor: default;
}

.centro {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  pointer-events: none;
  padding: 0 22%;
}

.centro strong {
  color: var(--text);
  font-size: 20px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  line-height: 1.15;
}

.tortas.varias .centro strong {
  font-size: 15px;
}

.centro span {
  margin-top: 2px;
  font-size: 11.5px;
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 100%;
}

/* Leyenda compacta tipo tabla: color, nombre, cifra y %, todo alineado y cerca */
.leyenda-torta {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  grid-template-columns: 10px minmax(0, 1fr) max-content max-content;
  column-gap: 0;
  flex: 1 1 220px;
  max-width: 420px;
}

.leyenda-torta li {
  display: contents;
}

.leyenda-torta li > * {
  padding: 5px 0;
  border-bottom: 1px solid var(--border);
  transition: opacity 0.15s;
}

.leyenda-torta li:last-child > * {
  border-bottom: none;
}

.leyenda-torta .muestra {
  align-self: center;
  padding: 0;
  border-bottom: none;
}

.leyenda-torta .nombre,
.leyenda-torta .cifra,
.leyenda-torta .pct {
  padding-left: 12px;
}

.leyenda-torta .nombre {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-2);
}

.leyenda-torta .cifra {
  text-align: right;
  color: var(--text);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.leyenda-torta .pct {
  min-width: 46px;
  text-align: right;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

.leyenda-torta li.activa .nombre {
  color: var(--text);
}

.apagada,
.leyenda-torta li.apagada > * {
  opacity: 0.3;
}

/* ---------- lista con barra fina (ranking, grupos, comparaciones) ---------- */
.lista {
  display: block;
}

/* Más de 8 filas: dos columnas, en orden de arriba hacia abajo */
.lista.larga {
  columns: 2 300px;
  column-gap: 36px;
}

.item {
  break-inside: avoid;
  padding: 7px 0 9px;
}

.item-linea {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 6px;
}

.item .etiqueta {
  flex: 1 1 auto;
  max-width: none;
  min-width: 0;
  font-size: 13px;
}

.puesto {
  display: inline-block;
  min-width: 22px;
  font-style: normal;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

.item .valor {
  flex: none;
  font-size: 13px;
}

.valor.par {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.valor.par .muestra:last-of-type {
  margin-left: 8px;
}

/* Barra fina tipo píldora sobre su pista: se lee el largo, la cifra está escrita arriba */
.lista .riel {
  display: block;
  height: 6px;
  border-radius: 999px;
  background: var(--pista);
  overflow: hidden;
}

.lista .riel + .riel {
  margin-top: 3px;
}

.lista .barra {
  height: 100%;
  border-radius: 999px;
}

.item:hover .barra {
  filter: brightness(1.12);
}

.item:hover .etiqueta {
  color: var(--text);
}

/* ---------- dona con segmentos redondeados ---------- */
.anillo {
  fill: none;
  stroke: var(--pista);
}

.segmento {
  fill: none;
  transition: stroke-width 0.15s, opacity 0.15s;
  cursor: default;
}

.t0 { stroke: var(--c0); }
.t1 { stroke: var(--c1); }
.t2 { stroke: var(--c2); }
.t3 { stroke: var(--c3); }
.t4 { stroke: var(--c4); }
.t5 { stroke: var(--c5); }
.t6 { stroke: var(--c6); }
.t7 { stroke: var(--c7); }
.t8 { stroke: var(--c8); }

.c-titulo {
  font-size: 11px !important;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  margin: 0 0 2px !important;
}

.centro strong {
  font-size: 22px;
}

.punto-leyenda {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  align-self: center;
}

.leyenda-torta .punto-leyenda {
  padding: 0;
  border-bottom: none;
}

/* ---------- línea: punto con halo y tooltip tipo tarjeta ---------- */
.halo {
  fill: var(--viz-1);
  opacity: 0.18;
}

.trazo {
  stroke-width: 2.5;
}

.tooltip {
  gap: 4px;
  padding: 9px 12px;
  min-width: 150px;
}

.t-fila {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--text-2);
}

.t-fila strong {
  margin-left: auto;
  padding-left: 14px;
}

.t-punto {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--viz-1);
}

/* ---------- movimiento ----------
   Al aparecer: cada fila sube y su barra crece desde la izquierda, en cascada; la línea se dibuja de
   izquierda a derecha y el área aparece después; la dona gira hasta su lugar. */
.lista .item,
.bloque,
.leyenda-torta li {
  animation: mv-subir var(--dur-2) var(--ease) both;
  animation-delay: calc(min(var(--i, 0), 12) * var(--paso));
}

.lista .barra {
  transform-origin: left center;
  animation: mv-crecer var(--dur-3) var(--ease) both;
  animation-delay: calc(min(var(--i, 0), 12) * var(--paso) + 80ms);
  transition: width var(--dur-2) var(--ease), filter 0.15s;
}

.lista .riel + .riel .barra {
  animation-delay: calc(min(var(--i, 0), 12) * var(--paso) + 160ms);
}

/* En los bloques, la cascada sigue dentro de cada bloque */
.bloque .item {
  animation-delay: calc(min(var(--i, 0), 6) * 90ms + min(var(--j, 0), 8) * var(--paso));
}

.bloque .barra {
  animation-delay: calc(min(var(--i, 0), 6) * 90ms + min(var(--j, 0), 8) * var(--paso) + 80ms);
}

.trazo {
  stroke-dasharray: 1;
  stroke-dashoffset: 1;
  animation: dibujar 1.1s var(--ease-io) forwards;
}

@keyframes dibujar {
  to { stroke-dashoffset: 0; }
}

.area {
  animation: mv-aparecer 0.7s var(--ease) 0.6s both;
}

.grid {
  animation: mv-aparecer var(--dur-2) var(--ease) both;
}

/* La lectura del punto se desliza entre fechas en vez de saltar */
.lectura {
  transition: transform 0.18s var(--ease);
  animation: mv-aparecer 0.15s ease both;
}

.lectura circle {
  transition: cy 0.18s var(--ease);
}

.tooltip {
  transition: left 0.18s var(--ease), top 0.18s var(--ease);
  animation: mv-aparecer 0.15s ease both;
}

.torta {
  animation: mv-aparecer var(--dur-2) var(--ease) both;
  animation-delay: calc(min(var(--i, 0), 8) * 90ms);
}

.dona svg {
  animation: girar 0.9s var(--ease) both;
  animation-delay: calc(min(var(--i, 0), 8) * 90ms);
}

@keyframes girar {
  from { opacity: 0; transform: rotate(-100deg) scale(0.85); }
  to { opacity: 1; transform: none; }
}

.centro-txt {
  display: flex;
  flex-direction: column;
  align-items: center;
  max-width: 100%;
  animation: mv-pop 0.22s var(--ease) both;
}

.leyenda-torta li {
  animation-delay: calc(min(var(--i, 0), 12) * 35ms + 120ms);
}

/* ---------- celular ---------- */
@media (max-width: 768px) {
  .chart {
    padding: 4px 0;
  }

  .etiqueta {
    max-width: 120px;
  }

  .valor small {
    min-width: 0;
  }

  .torta-cuerpo {
    justify-content: center;
  }

  .leyenda-torta {
    max-width: none;
  }

  .tortas.varias {
    grid-template-columns: 1fr;
  }
}
</style>
