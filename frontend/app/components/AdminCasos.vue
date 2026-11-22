<script setup lang="ts">
// Revisión de casos: cómo entendió el chat cada pregunta, qué respondió y por qué conviene mirarla.
// El administrador deja su veredicto (bien o mal entendida) y, si estuvo mal, cómo debió entenderse.

const props = defineProps<{ active: boolean }>()

interface Revision { veredicto: 'bien' | 'mal', nota: string, fecha: string, por: string }
interface Caso {
  n: number
  fecha: string
  rut: string
  nombre: string
  pregunta: string
  origen: string
  motor: string
  titulo: string
  ms: number | null
  ms_datos: number | null
  detenida: boolean
  contexto: Record<string, unknown> | null
  plan: Record<string, unknown> | Record<string, unknown>[] | null
  senales: { filtros_descartados?: Record<string, unknown>[], redaccion_descartada?: string[] } | null
  filtros: string[]
  texto: string
  modelo: string
  version: string
  motivos: string[]
  revision: Revision | null
  hilo: { n: number, hora: string, pregunta: string, titulo: string, actual: boolean }[]
}
type Filtro = 'pendientes' | 'todas' | 'mal' | 'revisadas'
interface Respuesta { casos: Caso[], cuenta: Record<Filtro, number>, hay_mas: boolean }

const { public: { apiBase } } = useRuntimeConfig()
const { expire } = useAuth()
const api = $fetch.create({
  baseURL: apiBase,
  onResponseError({ response }) {
    if (response.status === 401) expire()
  }
})

const dias = ref(14)
const filtro = ref<Filtro>('pendientes')
const conAdmins = ref(false)
const datos = ref<Respuesta | null>(null)
const cargando = ref(false)
const error = ref('')
// Caso al que se le está escribiendo la nota de "mal entendida", y su borrador
const anotando = ref<number | null>(null)
const nota = ref('')
const guardando = ref<number | null>(null)

const FILTROS: { clave: Filtro, texto: string }[] = [
  { clave: 'pendientes', texto: 'Por revisar' },
  { clave: 'mal', texto: 'Mal entendidas' },
  { clave: 'revisadas', texto: 'Revisadas' },
  { clave: 'todas', texto: 'Todas' }
]

async function cargar() {
  cargando.value = true
  error.value = ''
  try {
    datos.value = await api<Respuesta>('/api/admin/casos', { query: { dias: dias.value, filtro: filtro.value, admins: conAdmins.value } })
  } catch (err: any) {
    const d = err?.data?.detail
    error.value = typeof d === 'string' ? d : (err?.response ? 'No pude cargar los casos.' : 'No pude conectar con el servidor.')
  } finally {
    cargando.value = false
  }
}

watch(() => props.active, (activo) => {
  if (activo) cargar()
}, { immediate: true })
watch([dias, filtro, conAdmins], () => {
  if (props.active) cargar()
})

async function revisar(c: Caso, veredicto: 'bien' | 'mal' | '', texto = '') {
  guardando.value = c.n
  error.value = ''
  try {
    await api(`/api/admin/casos/${c.n}/revision`, { method: 'POST', body: { veredicto, nota: texto } })
    anotando.value = null
    nota.value = ''
    await cargar()
  } catch (err: any) {
    const d = err?.data?.detail
    error.value = typeof d === 'string' ? d : 'No pude guardar la revisión.'
  } finally {
    guardando.value = null
  }
}

function abrirNota(c: Caso) {
  anotando.value = c.n
  nota.value = c.revision?.veredicto === 'mal' ? c.revision.nota : ''
}

// ---------- cómo se muestra lo que entendió el modelo ----------

const CAMPOS: Record<string, string> = {
  intencion: 'Intención', agrupar_por: 'Desglose', desde: 'Desde', hasta: 'Hasta', facility: 'Planta',
  grupo_productor: 'Grupo productor', productor: 'Productor', huerto: 'Huerto', csg: 'CSG', especie: 'Especie',
  variedad: 'Variedad', transportista: 'Transportista', temporada: 'Temporada', lote: 'Lote', semana: 'Semana',
  usa_filtros_anteriores: 'Usa filtros anteriores', comparar_a: 'Compara', comparar_b: 'Con', limite: 'Cuántos',
  orden: 'Orden', medida: 'Medida', pregunta: 'Pregunta', dominio: 'Tema',
  // filtros que traía el chat (nombres de columna)
  Facilitie: 'Planta', NombreGrupoProductor: 'Grupo productor', Productor: 'Productor', NomPredio: 'Huerto',
  Especie: 'Especie', Variedad: 'Variedad', NombreTemporada: 'Temporada', Transportista: 'Transportista'
}

function valor(v: unknown): string {
  if (v === true) return 'Sí'
  if (v === false) return 'No'
  if (Array.isArray(v)) return v.map(valor).join(', ')
  if (v && typeof v === 'object') return Object.entries(v).map(([k, x]) => `${CAMPOS[k] ?? k}: ${valor(x)}`).join(' · ')
  return String(v ?? '')
}

function pares(o: Record<string, unknown> | null | undefined) {
  return Object.entries(o ?? {})
    .filter(([, v]) => v !== '' && v !== null && v !== undefined)
    .map(([k, v]) => ({ campo: CAMPOS[k] ?? k, valor: valor(v) }))
}

const planes = (c: Caso) => (Array.isArray(c.plan) ? c.plan : c.plan ? [c.plan] : [])

const corta = (f: string) => {
  const [d, h] = f.split(' ')
  const [, m, dia] = (d ?? '').split('-')
  return `${dia}-${m} ${(h ?? '').slice(0, 5)}`.trim()
}
const segundos = (ms: number | null) => (ms == null ? '' : `${(ms / 1000).toLocaleString('es-CL', { maximumFractionDigits: 1 })} s`)
const MOTORES: Record<string, string> = { ia: 'Modelo', reglas: 'Reglas (sin modelo)', error: 'Error', directo: 'Directo' }
</script>

<template>
  <div class="casos">
    <p class="hint">
      Cada pregunta con lo que entendió el modelo y lo que se respondió. «Por revisar» muestra las dudosas: las que el
      usuario detuvo, reformuló o valoró mal, las que el chat no supo responder y las que hubo que corregirle al modelo.
      Marca cada una como bien o mal entendida; las mal entendidas son la lista de trabajo para mejorar el chat.
    </p>

    <div class="barra">
      <select v-model.number="dias" aria-label="Período">
        <option :value="7">Últimos 7 días</option>
        <option :value="14">Últimos 14 días</option>
        <option :value="30">Últimos 30 días</option>
        <option :value="90">Últimos 90 días</option>
      </select>
      <label class="check">
        <input v-model="conAdmins" type="checkbox">
        <span>Incluir administradores</span>
      </label>
    </div>

    <nav class="filtros">
      <button v-for="f in FILTROS" :key="f.clave" type="button" :class="{ active: filtro === f.clave }" @click="filtro = f.clave">
        {{ f.texto }}<span v-if="datos" class="n">{{ datos.cuenta[f.clave] }}</span>
      </button>
    </nav>

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="cargando && !datos" class="empty">Cargando…</p>
    <p v-else-if="datos && !datos.casos.length" class="empty">
      {{ filtro === 'pendientes' ? 'No hay casos por revisar en el período.' : 'No hay casos con este filtro en el período.' }}
    </p>

    <article v-for="c in datos?.casos ?? []" :key="c.n" class="caso" :class="c.revision?.veredicto">
      <header>
        <span class="meta">{{ corta(c.fecha) }} · {{ c.nombre || c.rut }}<template v-if="c.origen"> · {{ c.origen }}</template></span>
        <span v-for="m in c.motivos" :key="m" class="motivo">{{ m }}</span>
      </header>

      <p class="pregunta">{{ c.pregunta }}</p>

      <section v-if="pares(c.contexto).length">
        <h4>El chat venía con</h4>
        <div class="chips"><span v-for="p in pares(c.contexto)" :key="p.campo"><b>{{ p.campo }}:</b> {{ p.valor }}</span></div>
      </section>

      <section>
        <h4>Cómo la entendió el modelo</h4>
        <template v-if="planes(c).length">
          <div v-for="(plan, i) in planes(c)" :key="i" class="chips">
            <span v-for="p in pares(plan)" :key="p.campo"><b>{{ p.campo }}:</b> {{ p.valor }}</span>
          </div>
        </template>
        <p v-else class="vacio">
          {{ c.motor === 'reglas' ? 'La respondió el motor por reglas, sin pasar por el modelo.'
            : c.version ? 'No pasó por el modelo.' : 'Sin registro: es anterior a que se guardara este dato.' }}
        </p>
        <ul v-if="c.senales?.filtros_descartados?.length || c.senales?.redaccion_descartada?.length" class="senales">
          <li v-for="(f, i) in c.senales?.filtros_descartados ?? []" :key="'f' + i">
            Se le quitó un filtro que la pregunta no nombraba: {{ valor(f) }}
          </li>
          <li v-for="(r, i) in c.senales?.redaccion_descartada ?? []" :key="'r' + i">
            Se descartó su redacción (traía cifras o afirmaciones que no estaban en los datos): «{{ r }}»
          </li>
        </ul>
      </section>

      <section>
        <h4>Qué se respondió</h4>
        <p class="respuesta">
          <strong>{{ c.titulo }}</strong>
          <span class="meta">
            {{ MOTORES[c.motor] ?? c.motor }}<template v-if="c.ms != null"> · {{ segundos(c.ms) }}</template>
            <template v-if="c.detenida"> · detenida por el usuario</template>
          </span>
        </p>
        <div v-if="c.filtros.length" class="chips"><span v-for="f in c.filtros" :key="f">{{ f }}</span></div>
        <p v-if="c.texto" class="texto">{{ c.texto }}</p>
      </section>

      <details v-if="c.hilo.length">
        <summary>Ver la conversación ({{ c.hilo.length }} preguntas)</summary>
        <ol class="hilo">
          <li v-for="h in c.hilo" :key="h.n" :class="{ actual: h.actual }">
            <span class="meta">{{ h.hora }}</span> {{ h.pregunta }} <span class="meta">→ {{ h.titulo }}</span>
          </li>
        </ol>
      </details>

      <footer>
        <p v-if="c.revision && anotando !== c.n" class="estado">
          <strong>{{ c.revision.veredicto === 'bien' ? 'Bien entendida' : 'Mal entendida' }}</strong>
          <span class="meta"> · {{ c.revision.por }} · {{ corta(c.revision.fecha) }}</span>
          <span v-if="c.revision.nota" class="nota">Debió entenderse: {{ c.revision.nota }}</span>
        </p>
        <form v-if="anotando === c.n" class="anotar" @submit.prevent="revisar(c, 'mal', nota)">
          <textarea v-model="nota" rows="3" maxlength="1500" placeholder="¿Cómo debió entenderse? Por ejemplo: «Santa Rosa» es el grupo productor, no el productor." />
          <div class="acciones">
            <button type="button" class="ghost" @click="anotando = null">Cancelar</button>
            <button type="submit" :disabled="guardando === c.n">Guardar como mal entendida</button>
          </div>
        </form>
        <div v-else class="acciones">
          <button type="button" class="ghost" :disabled="guardando === c.n || c.revision?.veredicto === 'bien'" @click="revisar(c, 'bien')">
            Bien entendida
          </button>
          <button type="button" class="ghost" :disabled="guardando === c.n" @click="abrirNota(c)">
            {{ c.revision?.veredicto === 'mal' ? 'Editar nota' : 'Mal entendida' }}
          </button>
          <button v-if="c.revision" type="button" class="ghost quitar" :disabled="guardando === c.n" @click="revisar(c, '')">Quitar revisión</button>
        </div>
      </footer>
    </article>

    <p v-if="datos?.hay_mas" class="hint">Se muestran los 150 más recientes. Acorta el período o revisa estos para ver el resto.</p>
  </div>
</template>

<style scoped>
.hint,
.empty {
  margin: 0 0 12px;
  font-size: 13px;
  line-height: 1.45;
  color: var(--muted);
}

.error {
  margin: 0 0 12px;
  padding: 9px 12px;
  border-radius: 9px;
  background: var(--danger-bg);
  color: var(--danger);
  font-size: 13px;
}

.barra {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 10px;
}

select,
textarea {
  background: var(--panel-2);
  color: var(--text);
  border: 1px solid var(--border-strong);
  border-radius: 9px;
  padding: 7px 10px;
  font: inherit;
  font-size: 14px;
}

.check {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--text-2);
  cursor: pointer;
}

.filtros {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 14px;
}

.filtros button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: transparent;
  color: var(--text-2);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 5px 12px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.filtros button.active {
  background: var(--chip-bg);
  color: var(--text);
  border-color: var(--border-strong);
}

.filtros .n {
  font-size: 12px;
  color: var(--muted);
}

.caso {
  margin-bottom: 12px;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--panel-2);
  font-size: 13px;
  color: var(--text);
}

.caso.mal {
  border-color: var(--danger-border);
}

.caso.bien {
  border-color: color-mix(in srgb, var(--ok) 45%, var(--border));
}

.caso header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}

.meta {
  font-size: 11px;
  color: var(--muted);
}

.motivo {
  padding: 2px 8px;
  border-radius: 10px;
  background: var(--danger-bg);
  color: var(--danger);
  font-size: 11px;
}

.pregunta {
  margin: 0 0 10px;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.35;
  overflow-wrap: anywhere;
}

section {
  margin-bottom: 10px;
}

h4 {
  margin: 0 0 5px;
  font-size: 11px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--text-3);
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-bottom: 4px;
}

.chips span {
  padding: 3px 8px;
  border: 1px solid var(--chip-border);
  border-radius: 8px;
  background: var(--chip-bg);
  font-size: 12px;
  overflow-wrap: anywhere;
}

.chips b {
  font-weight: 600;
  color: var(--text-3);
}

.vacio {
  margin: 0;
  font-size: 12px;
  color: var(--muted);
}

.senales {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 12px;
  color: var(--danger);
}

.respuesta {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  margin: 0 0 5px;
}

.texto {
  margin: 4px 0 0;
  font-size: 12.5px;
  line-height: 1.45;
  color: var(--text-2);
  overflow-wrap: anywhere;
}

details {
  margin-bottom: 10px;
  font-size: 12px;
}

summary {
  color: var(--text-3);
  cursor: pointer;
}

.hilo {
  margin: 6px 0 0;
  padding-left: 20px;
}

.hilo li {
  padding: 2px 0;
  color: var(--text-2);
  overflow-wrap: anywhere;
}

.hilo li.actual {
  color: var(--text);
  font-weight: 600;
}

footer {
  padding-top: 10px;
  border-top: 1px solid var(--border);
}

.estado {
  margin: 0 0 8px;
}

.nota {
  display: block;
  margin-top: 4px;
  color: var(--text-2);
  overflow-wrap: anywhere;
}

.anotar textarea {
  width: 100%;
  box-sizing: border-box;
  margin-bottom: 8px;
  resize: vertical;
}

.acciones {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

button {
  background: var(--accent);
  color: var(--accent-text);
  border: 1px solid transparent;
  border-radius: 9px;
  padding: 6px 12px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

button.ghost {
  background: transparent;
  color: var(--text-2);
  border-color: var(--border-strong);
  font-weight: 500;
}

button.ghost:hover:not(:disabled) {
  background: var(--hover);
}

button.quitar {
  margin-left: auto;
  border-color: transparent;
  color: var(--muted);
}

button:disabled {
  opacity: 0.5;
  cursor: default;
}
</style>
