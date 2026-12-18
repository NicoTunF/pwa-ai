<script setup lang="ts">
// Panel de administración: uso del chat, quiénes responden solicitudes, bloqueos y registro de acciones.
// Solo lo ven los administradores; el backend vuelve a comprobarlo en cada ruta. Los administradores los asigna y
// los quita únicamente el super administrador (SUPER_ADMIN_RUT en el servidor), y a él nadie más le cambia nada.

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()

interface Uso {
  dias: number
  consultas: number
  rapidas: number
  usuarios_activos: number
  mediana_ms: number | null
  bajo_5s: number | null
  bajo_20s: number | null
  // Lo que demoran en aparecer las cifras (la meta es menos de 5 s); se mide desde que existe el dato
  cifras_medidas: number
  cifras_mediana_ms: number | null
  cifras_bajo_5s: number | null
  por_dia: { dia: string, consultas: number }[]
  por_usuario: { rut: string, nombre: string, consultas: number, descargas: number, ultima: string }[]
  motores: Record<string, number>
  sin_respuesta: { fecha: string, rut: string, nombre: string, pregunta: string, motivo: string }[]
  descargas: { fecha: string, rut: string, nombre: string, que: string, filas: string }[]
  descargas_total: number
  valoraciones: { sirvio: number, no_sirvio: number }
  no_sirvieron: { fecha: string, rut: string, nombre: string, pregunta: string, titulo: string }[]
  solicitudes: { abiertas: number, respondidas: number, cerradas: number }
  faltas: { fecha: string, rut: string, nombre: string, motivo: string, pregunta: string, n: number, falso: boolean }[]
  // Reportería: temas de las preguntas, dónde se va el tiempo, respuestas descargadas e ingresos a la app
  dominios: Record<string, number>
  etapas: { entender_ms: number | null, base_ms: number | null, redactar_ms: number | null }
  descargadas: number
  accesos: { ok: number, fallidos: number, usuarios: number, sin_preguntar: number }
}
interface Activo {
  rut: string
  nombre: string
  estado: 'en_linea' | 'hoy' | 'sesion' | 'inactivo'
  ingreso: string
  ultima: string
  dias: number
  preguntas_hoy: number
  canal: string
  bloqueado: boolean
  admin: boolean
  superadmin: boolean
}
interface Activos { minutos: number, en_linea: number, hoy: number, semana: number, sin_volver: number, total: number, usuarios: Activo[] }
interface Accion { fecha: string, rut: string, nombre: string, accion: string, detalle: string }
interface Responsable { rut: string, nombre: string, agregado: string, por: string }
interface Administrador { rut: string, nombre: string, super: boolean, agregado: string, por: string }
interface Bloqueo { rut: string, nombre: string, nivel: number, desde: string, hasta: string | null, vigente: boolean, ultima_pregunta: string, motivo: string }

const { public: { apiBase } } = useRuntimeConfig()
const { expire } = useAuth()
const { confirm } = useConfirm()
const api = $fetch.create({
  baseURL: apiBase,
  onResponseError({ response }) {
    if (response.status === 401) expire()
  }
})

const vista = ref<'uso' | 'usuarios' | 'revision' | 'responsables' | 'bloqueos' | 'registro'>('uso')
const dias = ref(14)
// Las pruebas de los administradores quedan fuera del uso, salvo que se pidan
const conAdmins = ref(false)
const acciones = ref<Accion[]>([])
const bajando = ref(false)
const uso = ref<Uso | null>(null)
const activos = ref<Activos | null>(null)
const responsables = ref<Responsable[]>([])
const bloqueos = ref<Bloqueo[]>([])
const maximo = ref(3)
const cargando = ref(false)
const error = ref('')
const nuevo = reactive({ rut: '', nombre: '' })
// Administradores: todos los ven; solo el super administrador puede asignar y quitar (puedoCambiar)
const administradores = ref<Administrador[]>([])
const puedoCambiar = ref(false)
const haySuper = ref(true)
const nuevoAdmin = reactive({ rut: '', nombre: '' })
const superNombre = computed(() => {
  const s = administradores.value.find(a => a.super)
  return s ? (s.nombre || s.rut) : ''
})

function detalle(err: any, porDefecto: string) {
  const d = err?.data?.detail
  return typeof d === 'string' ? d : (err?.response ? porDefecto : 'No pude conectar con el servidor.')
}

async function cargar(silencio = false) {
  cargando.value = !silencio
  error.value = ''
  try {
    if (vista.value === 'revision') {
      // la pestaña de revisión carga lo suyo (AdminCasos)
    } else if (vista.value === 'uso') {
      uso.value = await api<Uso>('/api/admin/uso', { query: { dias: dias.value, admins: conAdmins.value } })
    } else if (vista.value === 'usuarios') {
      const [a, adm] = await Promise.all([
        api<Activos>('/api/admin/usuarios', { query: { admins: conAdmins.value } }),
        api<{ administradores: Administrador[], puedo_cambiar: boolean, hay_super: boolean }>('/api/admin/administradores')
      ])
      activos.value = a
      administradores.value = adm.administradores
      puedoCambiar.value = adm.puedo_cambiar
      haySuper.value = adm.hay_super
    } else if (vista.value === 'responsables') {
      responsables.value = (await api<{ responsables: Responsable[] }>('/api/admin/responsables')).responsables
    } else if (vista.value === 'registro') {
      acciones.value = (await api<{ acciones: Accion[] }>('/api/admin/auditoria')).acciones
    } else {
      const r = await api<{ bloqueos: Bloqueo[], maximo: number }>('/api/admin/bloqueos')
      bloqueos.value = r.bloqueos
      maximo.value = r.maximo
    }
  } catch (err: any) {
    error.value = detalle(err, 'No pude cargar la información.')
  } finally {
    cargando.value = false
  }
}

watch(() => props.open, (abierto) => {
  if (abierto) cargar()
})
watch([vista, dias, conAdmins], () => {
  if (props.open) cargar()
})

// La lista de usuarios activos se refresca sola mientras se está mirando
let refresco: ReturnType<typeof setInterval> | undefined
watch([() => props.open, vista], ([abierto, cual]) => {
  if (refresco) clearInterval(refresco)
  refresco = undefined
  if (abierto && cual === 'usuarios') {
    refresco = setInterval(() => {
      if (document.visibilityState === 'visible') cargar(true)
    }, 30_000)
  }
})
const ESTADOS: Record<Activo['estado'], string> = { en_linea: 'En línea', hoy: 'Activo hoy', sesion: 'Sesión vigente', inactivo: 'Inactivo' }

// Todo lo de administración (uso, consultas, revisión, valoraciones, feedback, bloqueos, responsables y
// registro de acciones) en un solo Excel, una hoja por tema
const exportando = ref(false)
async function exportarTodo() {
  exportando.value = true
  error.value = ''
  try {
    const blob = await api<Blob>('/api/admin/export', { query: { dias: dias.value, admins: conAdmins.value }, responseType: 'blob' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `administracion-chat-fruta-${new Date().toISOString().slice(0, 10)}.xlsx`
    a.click()
    URL.revokeObjectURL(url)
  } catch (err: any) {
    error.value = detalle(err, 'No pude generar el Excel.')
  } finally {
    exportando.value = false
  }
}

// El registro del período (consultas y descargas, fila por fila) en Excel
async function descargarRegistro() {
  bajando.value = true
  error.value = ''
  try {
    const blob = await api<Blob>('/api/admin/uso/export', { query: { dias: dias.value, admins: conAdmins.value }, responseType: 'blob' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `registro-uso-${new Date().toISOString().slice(0, 10)}.xlsx`
    a.click()
    URL.revokeObjectURL(url)
  } catch (err: any) {
    error.value = detalle(err, 'No pude descargar el registro.')
  } finally {
    bajando.value = false
  }
}

async function agregar() {
  error.value = ''
  try {
    await api('/api/admin/responsables', { method: 'POST', body: { rut: nuevo.rut, nombre: nuevo.nombre } })
    nuevo.rut = ''
    nuevo.nombre = ''
    await cargar()
  } catch (err: any) {
    error.value = detalle(err, 'No pude agregar al responsable.')
  }
}

async function quitar(r: Responsable) {
  const ok = await confirm({
    title: '¿Quitar a este responsable?',
    message: `${r.nombre || r.rut} dejará de ver la bandeja de feedback.`,
    confirmText: 'Quitar',
    danger: true
  })
  if (!ok) return
  try {
    await api(`/api/admin/responsables/${encodeURIComponent(r.rut)}`, { method: 'DELETE' })
    await cargar()
  } catch (err: any) {
    error.value = detalle(err, 'No pude quitar al responsable.')
  }
}

// Permisos de administrador: solo el super administrador los da y los quita (el backend lo vuelve a comprobar)
async function hacerAdmin(u: { rut: string, nombre: string }) {
  const ok = await confirm({
    title: '¿Dar permisos de administrador?',
    message: `${u.nombre || u.rut} verá este panel completo: uso, registro de consultas con datos de los productores, ` +
      'revisión, bloqueos y responsables, y podrá hacer cambios en ellos. No podrá asignar ni quitar administradores.',
    confirmText: 'Hacer administrador'
  })
  if (!ok) return false
  error.value = ''
  try {
    await api('/api/admin/administradores', { method: 'POST', body: { rut: u.rut, nombre: u.nombre } })
    await cargar(true)
    return true
  } catch (err: any) {
    error.value = detalle(err, 'No pude asignar los permisos de administrador.')
    return false
  }
}

async function quitarAdmin(u: { rut: string, nombre: string }) {
  const ok = await confirm({
    title: '¿Quitar los permisos de administrador?',
    message: `${u.nombre || u.rut} dejará de ver el panel de administración y seguirá usando el chat como cualquier usuario.`,
    confirmText: 'Quitar permisos',
    danger: true
  })
  if (!ok) return
  error.value = ''
  try {
    await api(`/api/admin/administradores/${encodeURIComponent(u.rut)}`, { method: 'DELETE' })
    await cargar(true)
  } catch (err: any) {
    error.value = detalle(err, 'No pude quitar los permisos de administrador.')
  }
}

// Para alguien que todavía no ha entrado a la app (no está en la lista de usuarios)
async function agregarAdmin() {
  if (await hacerAdmin({ rut: nuevoAdmin.rut.trim(), nombre: nuevoAdmin.nombre.trim() })) {
    nuevoAdmin.rut = ''
    nuevoAdmin.nombre = ''
  }
}

// Una pregunta detectada como maliciosa que no lo era: deja de contar y queda como ejemplo para afinar la detección
async function noMaliciosa(f: Uso['faltas'][number]) {
  try {
    await api(`/api/admin/faltas/${f.n}/falso`, { method: 'POST', body: { falso: !f.falso } })
    await cargar()
  } catch (err: any) {
    error.value = detalle(err, 'No pude guardar el cambio.')
  }
}

async function desbloquear(b: Bloqueo) {
  const ok = await confirm({
    title: '¿Desbloquear a este usuario?',
    message: `${b.nombre || b.rut} podrá volver a usar el chat y parte de cero. Sus faltas quedan guardadas como evidencia, pero dejan de contar.`,
    confirmText: 'Desbloquear'
  })
  if (!ok) return
  try {
    await api(`/api/admin/bloqueos/${encodeURIComponent(b.rut)}/desbloquear`, { method: 'POST' })
    await cargar()
  } catch (err: any) {
    error.value = detalle(err, 'No pude desbloquear al usuario.')
  }
}

// Las barras del gráfico: una por día; en un período largo, una por mes (cientos de barras no se leen)
const porMes = computed(() => (uso.value?.por_dia.length ?? 0) > 62)
const barras = computed(() => {
  const dias = uso.value?.por_dia ?? []
  if (!porMes.value) return dias.map(d => ({ clave: d.dia, rotulo: `${d.dia.slice(8)}-${d.dia.slice(5, 7)}`, consultas: d.consultas }))
  const meses = new Map<string, number>()
  for (const d of dias) meses.set(d.dia.slice(0, 7), (meses.get(d.dia.slice(0, 7)) ?? 0) + d.consultas)
  return [...meses].map(([mes, consultas]) => ({ clave: mes, rotulo: `${mes.slice(5)}-${mes.slice(2, 4)}`, consultas }))
})
const maxDia = computed(() => Math.max(1, ...barras.value.map(d => d.consultas)))
const segundos = (ms: number | null) => (ms == null ? '—' : `${(ms / 1000).toLocaleString('es-CL', { maximumFractionDigits: 1 })} s`)
const pct = (v: number | null) => (v == null ? '—' : `${v.toLocaleString('es-CL')} %`)
const corta = (f: string) => {
  const [d, h] = f.split(' ')
  const [, m, dia] = (d ?? '').split('-')
  return `${dia}-${m} ${(h ?? '').slice(0, 5)}`.trim()
}
const NIVELES: Record<number, string> = { 1: '30 minutos', 2: '1 hora' }

function onKey(e: KeyboardEvent) {
  if (props.open && e.key === 'Escape') emit('close')
}
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey)
  if (refresco) clearInterval(refresco)
})
</script>

<template>
  <Transition name="panel">
    <div v-if="open" class="overlay" @click.self="emit('close')">
      <section class="panel" role="dialog" aria-modal="true" aria-label="Administración">
        <header class="head">
          <h2>Administración</h2>
          <button
            type="button"
            class="ghost exportar"
            :disabled="exportando"
            :title="`Uso, consultas, revisión, valoraciones, feedback, bloqueos, responsables y registro de acciones de ${dias >= 3650 ? 'todo el registro' : `los últimos ${dias} días`}`"
            @click="exportarTodo"
          >
            {{ exportando ? 'Preparando…' : 'Exportar todo a Excel' }}
          </button>
          <button type="button" class="icon" title="Cerrar" aria-label="Cerrar" @click="emit('close')">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </header>

        <nav class="tabs">
          <button type="button" :class="{ active: vista === 'uso' }" @click="vista = 'uso'">Uso</button>
          <button type="button" :class="{ active: vista === 'usuarios' }" @click="vista = 'usuarios'">Usuarios</button>
          <button type="button" :class="{ active: vista === 'revision' }" @click="vista = 'revision'">Revisión</button>
          <button type="button" :class="{ active: vista === 'responsables' }" @click="vista = 'responsables'">Responsables</button>
          <button type="button" :class="{ active: vista === 'bloqueos' }" @click="vista = 'bloqueos'">Bloqueos</button>
          <button type="button" :class="{ active: vista === 'registro' }" @click="vista = 'registro'">Registro</button>
        </nav>

        <p v-if="error" class="error">{{ error }}</p>

        <div class="body">
          <!-- Uso -->
          <template v-if="vista === 'uso'">
            <label class="periodo">
              <span>Período</span>
              <select v-model.number="dias">
                <option :value="7">Últimos 7 días</option>
                <option :value="14">Últimos 14 días</option>
                <option :value="30">Últimos 30 días</option>
                <option :value="90">Últimos 90 días</option>
                <option :value="180">Últimos 6 meses</option>
                <option :value="365">Último año</option>
                <option :value="3650">Todo el registro</option>
              </select>
              <button type="button" class="ghost bajar" :disabled="bajando" @click="descargarRegistro">
                {{ bajando ? 'Preparando…' : 'Descargar Excel' }}
              </button>
            </label>
            <label class="check">
              <input v-model="conAdmins" type="checkbox">
              <span>Incluir lo que hicieron los administradores (sus pruebas)</span>
            </label>
            <p v-if="cargando && !uso" class="empty">Cargando…</p>
            <template v-if="uso">
              <div class="stats">
                <div><strong>{{ uso.consultas.toLocaleString('es-CL') }}</strong><span>Consultas</span></div>
                <div><strong>{{ uso.usuarios_activos }}</strong><span>Usuarios activos</span></div>
                <div><strong>{{ segundos(uso.cifras_mediana_ms) }}</strong><span>Cifras en pantalla (mediana)</span></div>
                <div :class="{ alerta: uso.cifras_bajo_5s != null && uso.cifras_bajo_5s < 90 }">
                  <strong>{{ pct(uso.cifras_bajo_5s) }}</strong><span>Cifras bajo 5 s (meta)</span>
                </div>
                <div><strong>{{ segundos(uso.mediana_ms) }}</strong><span>Respuesta completa (mediana)</span></div>
                <div><strong>{{ uso.valoraciones.sirvio }} / {{ uso.valoraciones.no_sirvio }}</strong><span>Sirvió / no sirvió</span></div>
                <div><strong>{{ uso.solicitudes.abiertas }}</strong><span>Feedback por atender</span></div>
                <div><strong>{{ uso.sin_respuesta.length }}</strong><span>Sin respuesta</span></div>
              </div>
              <p class="hint nota">
                La meta de 5 segundos se mide hasta que las cifras aparecen en pantalla; la respuesta completa incluye
                además la redacción.
                <template v-if="!uso.cifras_medidas"> Todavía no hay preguntas con ese dato: se registra desde esta versión.</template>
                <template v-else> Medido en {{ uso.cifras_medidas }} {{ uso.cifras_medidas === 1 ? 'pregunta' : 'preguntas' }}.</template>
                <template v-if="uso.rapidas"> De las consultas, {{ uso.rapidas }} {{ uso.rapidas === 1 ? 'fue' : 'fueron' }} con los botones de consulta rápida.</template>
              </p>

              <ul class="datos">
                <li>
                  <b>Ingresos:</b> {{ uso.accesos.ok }} de {{ uso.accesos.usuarios }}
                  {{ uso.accesos.usuarios === 1 ? 'persona' : 'personas' }}<template v-if="uso.accesos.sin_preguntar">;
                    {{ uso.accesos.sin_preguntar }} {{ uso.accesos.sin_preguntar === 1 ? 'entró y no preguntó' : 'entraron y no preguntaron' }}</template>.
                  Intentos fallidos: {{ uso.accesos.fallidos }}.
                </li>
                <li v-if="Object.keys(uso.dominios).length">
                  <b>Temas:</b>
                  {{ Object.entries(uso.dominios).sort((a, b) => b[1] - a[1]).map(([d, n]) => `${d} ${n}`).join(' · ') }}
                </li>
                <li v-if="uso.etapas.entender_ms != null || uso.etapas.base_ms != null || uso.etapas.redactar_ms != null">
                  <b>Dónde se va el tiempo (mediana):</b>
                  entender {{ segundos(uso.etapas.entender_ms) }} · consultar la base {{ segundos(uso.etapas.base_ms) }} ·
                  redactar {{ segundos(uso.etapas.redactar_ms) }}
                </li>
                <li v-if="uso.descargadas">
                  <b>Respuestas descargadas:</b> {{ uso.descargadas }} (quien se lleva una respuesta en Excel o PDF, la usó)
                </li>
              </ul>

              <h3>{{ porMes ? 'Consultas por mes' : 'Consultas por día' }}</h3>
              <p v-if="!uso.por_dia.length" class="hint">Sin consultas en el período.</p>
              <div v-else class="dias">
                <div v-for="d in barras" :key="d.clave" class="dia" :class="{ mes: porMes }" :title="`${d.clave}: ${d.consultas}`">
                  <span class="n">{{ d.consultas }}</span>
                  <span class="barra" :style="{ height: `${Math.max(4, 82 * d.consultas / maxDia)}%` }" />
                  <span class="f">{{ d.rotulo }}</span>
                </div>
              </div>

              <h3>Por usuario</h3>
              <table v-if="uso.por_usuario.length">
                <thead><tr><th>Usuario</th><th class="num">Consultas</th><th class="num">Descargas</th><th>Última</th></tr></thead>
                <tbody>
                  <tr v-for="u in uso.por_usuario" :key="u.rut">
                    <td :title="u.rut">{{ u.nombre || u.rut }}</td><td class="num">{{ u.consultas }}</td>
                    <td class="num">{{ u.descargas }}</td><td>{{ corta(u.ultima) }}</td>
                  </tr>
                </tbody>
              </table>
              <p v-else class="hint">Nadie ha consultado en el período.</p>

              <h3>Preguntas sin respuesta</h3>
              <p v-if="!uso.sin_respuesta.length" class="hint">Ninguna.</p>
              <ul v-else class="lista">
                <li v-for="(s, i) in uso.sin_respuesta" :key="i">
                  <span class="meta">{{ corta(s.fecha) }} · {{ s.nombre || s.rut }} · {{ s.motivo }}</span>
                  {{ s.pregunta }}
                </li>
              </ul>

              <h3>Descargas ({{ uso.descargas_total }})</h3>
              <p v-if="!uso.descargas.length" class="hint">Nadie ha descargado datos en el período.</p>
              <ul v-else class="lista">
                <li v-for="(s, i) in uso.descargas" :key="i">
                  <span class="meta">{{ corta(s.fecha) }} · {{ s.nombre || s.rut }} · {{ s.filas }}</span>
                  {{ s.que }}
                </li>
              </ul>

              <h3>Respuestas que no sirvieron</h3>
              <p v-if="!uso.no_sirvieron.length" class="hint">Ninguna.</p>
              <ul v-else class="lista">
                <li v-for="(s, i) in uso.no_sirvieron" :key="i">
                  <span class="meta">{{ corta(s.fecha) }} · {{ s.nombre || s.rut }} · {{ s.titulo }}</span>
                  {{ s.pregunta }}
                </li>
              </ul>

              <h3>Preguntas maliciosas</h3>
              <p v-if="!uso.faltas.length" class="hint">Ninguna.</p>
              <ul v-else class="lista">
                <li v-for="s in uso.faltas" :key="s.n" :class="{ falsa: s.falso }">
                  <span class="meta">
                    {{ corta(s.fecha) }} · {{ s.nombre || s.rut }} · {{ s.motivo }}<template v-if="s.falso"> · no era maliciosa</template>
                    <button
                      type="button"
                      class="enlace"
                      :title="s.falso ? 'Vuelve a contarla como maliciosa' : 'Deja de contar para el bloqueo y queda como ejemplo de detección equivocada'"
                      @click="noMaliciosa(s)"
                    >
                      {{ s.falso ? 'Deshacer' : 'No era maliciosa' }}
                    </button>
                  </span>
                  {{ s.pregunta }}
                </li>
              </ul>
            </template>
          </template>

          <!-- Usuarios activos -->
          <template v-else-if="vista === 'usuarios'">
            <p class="hint">
              Quién tiene la app abierta ahora y cuándo se vio por última vez a cada usuario. «En línea» es actividad en los
              últimos {{ activos?.minutos ?? 5 }} minutos; la lista se actualiza sola cada 30 segundos.
            </p>
            <label class="check">
              <input v-model="conAdmins" type="checkbox">
              <span>Incluir a los administradores</span>
            </label>
            <p v-if="cargando && !activos" class="empty">Cargando…</p>
            <template v-if="activos">
              <div class="stats">
                <div :class="{ vivo: activos.en_linea > 0 }"><strong>{{ activos.en_linea }}</strong><span>En línea ahora</span></div>
                <div><strong>{{ activos.hoy }}</strong><span>Activos hoy</span></div>
                <div><strong>{{ activos.semana }}</strong><span>Activos en 7 días</span></div>
                <div><strong>{{ activos.sin_volver }}</strong><span>Sin volver en 30 días</span></div>
              </div>
              <p v-if="!activos.usuarios.length" class="hint nota">Todavía no se ha visto a ningún usuario.</p>
              <table v-else class="activos">
                <thead>
                  <tr>
                    <th>Usuario</th><th>Estado</th><th>Ingresó</th><th>Última actividad</th><th class="num">Preguntas hoy</th>
                    <th v-if="puedoCambiar" class="num">Administrador</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="u in activos.usuarios" :key="u.rut">
                    <td :title="u.rut">
                      {{ u.nombre || u.rut }}
                      <span v-if="u.superadmin" class="marca rol">Super admin</span>
                      <span v-else-if="u.admin" class="marca rol">Admin</span>
                      <span v-if="u.canal === 'telegram'" class="marca">Telegram</span>
                      <span v-if="u.bloqueado" class="marca mal">Bloqueado</span>
                    </td>
                    <td><span class="estado" :class="u.estado"><i />{{ ESTADOS[u.estado] }}</span></td>
                    <td>{{ u.ingreso ? corta(u.ingreso) : '—' }}</td>
                    <td>{{ corta(u.ultima) }}</td>
                    <td class="num">{{ u.preguntas_hoy || '—' }}</td>
                    <td v-if="puedoCambiar" class="num">
                      <span v-if="u.superadmin" class="hint-celda">Tú</span>
                      <span v-else-if="u.canal === 'telegram'" class="hint-celda" title="Los usuarios de Telegram no tienen RUT ni ven el panel">—</span>
                      <button v-else-if="u.admin" type="button" class="ghost mini" @click="quitarAdmin(u)">Quitar admin</button>
                      <button v-else type="button" class="ghost mini" @click="hacerAdmin(u)">Hacer admin</button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </template>

            <h3>Administradores</h3>
            <p class="hint">
              <template v-if="puedoCambiar">
                Eres el super administrador: solo tú puedes dar y quitar permisos de administrador, y nadie más puede hacerte
                cambios. Los administradores ven este panel completo y pueden hacer cambios, salvo sobre ti.
              </template>
              <template v-else-if="haySuper">
                Solo el super administrador<template v-if="superNombre"> ({{ superNombre }})</template> puede dar y quitar
                permisos de administrador. Los administradores pueden hacer cambios en el panel, pero nunca sobre él.
              </template>
              <template v-else>
                No hay super administrador definido en el servidor (SUPER_ADMIN_RUT): por ahora nadie puede dar ni quitar
                permisos de administrador desde aquí.
              </template>
            </p>
            <form v-if="puedoCambiar" class="alta" @submit.prevent="agregarAdmin">
              <input v-model="nuevoAdmin.rut" placeholder="RUT (12.345.678-9)" maxlength="14" required>
              <input v-model="nuevoAdmin.nombre" placeholder="Nombre" maxlength="80">
              <button type="submit" :disabled="!nuevoAdmin.rut.trim()">Hacer admin</button>
            </form>
            <table v-if="administradores.length">
              <thead><tr><th>Nombre</th><th>RUT</th><th>Rol</th><th>Agregado</th><th v-if="puedoCambiar" /></tr></thead>
              <tbody>
                <tr v-for="a in administradores" :key="a.rut">
                  <td>{{ a.nombre || '—' }}</td>
                  <td>{{ a.rut }}</td>
                  <td>{{ a.super ? 'Super administrador' : 'Administrador' }}</td>
                  <td :title="a.por ? `Por ${a.por}` : ''">{{ a.super ? 'Servidor' : corta(a.agregado) }}</td>
                  <td v-if="puedoCambiar" class="num">
                    <button v-if="!a.super" type="button" class="ghost mini" @click="quitarAdmin(a)">Quitar</button>
                  </td>
                </tr>
              </tbody>
            </table>
          </template>

          <!-- Revisión de casos -->
          <AdminCasos v-else-if="vista === 'revision'" :active="open && vista === 'revision'" />

          <!-- Responsables de solicitudes -->
          <template v-else-if="vista === 'responsables'">
            <p class="hint">
              Quienes aparecen aquí ven la bandeja de feedback y pueden responderlo. Los administradores
              ya la ven. Quién puede entrar a la app lo define sistuniche, no esta lista.
            </p>
            <form class="alta" @submit.prevent="agregar">
              <input v-model="nuevo.rut" placeholder="RUT (12.345.678-9)" maxlength="14" required>
              <input v-model="nuevo.nombre" placeholder="Nombre" maxlength="80">
              <button type="submit" :disabled="!nuevo.rut.trim()">Agregar</button>
            </form>
            <p v-if="!responsables.length && !cargando" class="hint">Todavía no hay responsables además de los administradores.</p>
            <table v-else>
              <thead><tr><th>RUT</th><th>Nombre</th><th>Agregado</th><th /></tr></thead>
              <tbody>
                <tr v-for="r in responsables" :key="r.rut">
                  <td>{{ r.rut }}</td><td>{{ r.nombre }}</td><td>{{ corta(r.agregado) }}</td>
                  <td class="num"><button type="button" class="ghost" @click="quitar(r)">Quitar</button></td>
                </tr>
              </tbody>
            </table>
          </template>

          <!-- Registro de lo que hicieron los administradores -->
          <template v-else-if="vista === 'registro'">
            <p class="hint">
              Lo que hizo cada administrador desde este panel: permisos de administrador dados o quitados, responsables de
              feedback agregados o quitados, desbloqueos y descargas del registro de uso. No se puede editar ni borrar desde la app.
            </p>
            <p v-if="!acciones.length && !cargando" class="hint">Todavía no hay acciones registradas.</p>
            <ul v-else class="lista">
              <li v-for="(a, i) in acciones" :key="i">
                <span class="meta">{{ corta(a.fecha) }} · {{ a.nombre || a.rut }}</span>
                {{ a.accion }}<template v-if="a.detalle">: {{ a.detalle }}</template>
              </li>
            </ul>
          </template>

          <!-- Bloqueos -->
          <template v-else>
            <p class="hint">
              Se admiten {{ maximo - 1 }} preguntas maliciosas por día; a la {{ maximo }}.ª el usuario queda bloqueado
              30 minutos, si reincide 1 hora, y la tercera vez hasta que lo desbloquees aquí. Al desbloquear, sus
              faltas se conservan como evidencia (se ven en Uso), pero dejan de contar.
            </p>
            <p v-if="!bloqueos.length && !cargando" class="hint">Nadie ha sido bloqueado.</p>
            <article v-for="b in bloqueos" :key="b.rut" class="bloqueo" :class="{ vigente: b.vigente }">
              <div>
                <strong>{{ b.nombre || b.rut }}</strong>
                <span class="meta">
                  {{ b.vigente ? 'Bloqueado' : 'Bloqueo vencido' }} · nivel {{ b.nivel }}
                  ({{ NIVELES[b.nivel] ?? 'hasta desbloqueo' }}) · desde {{ corta(b.desde) }}
                  <template v-if="b.hasta"> hasta {{ corta(b.hasta) }}</template>
                </span>
                <span class="meta">{{ b.motivo }}: «{{ b.ultima_pregunta }}»</span>
              </div>
              <button type="button" @click="desbloquear(b)">{{ b.vigente ? 'Desbloquear' : 'Partir de cero' }}</button>
            </article>
          </template>
        </div>
      </section>
    </div>
  </Transition>
</template>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  z-index: 40;
  display: flex;
  justify-content: flex-end;
  background: var(--backdrop);
  backdrop-filter: blur(2px);
}

.panel {
  display: flex;
  flex-direction: column;
  width: 100%;
  max-width: 620px;
  height: 100%;
  background: var(--panel);
  border-left: 1px solid var(--border-2);
  box-shadow: -20px 0 60px rgba(0, 0, 0, 0.3);
}

.head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 18px 10px;
}

.head .exportar {
  margin-left: auto;
  margin-right: 8px;
}

.head h2 {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
  color: var(--text);
}

.tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 0 18px 12px;
  border-bottom: 1px solid var(--border);
}

.tabs button {
  background: transparent;
  color: var(--text-2);
  border: 1px solid transparent;
  border-radius: 9px;
  padding: 6px 12px;
  font-size: 14px;
  font-weight: 500;
}

.tabs button:hover {
  background: var(--hover);
  filter: none;
}

.tabs button.active {
  background: var(--chip-bg);
  color: var(--text);
  border-color: var(--border-strong);
}

.body {
  flex: 1;
  overflow-y: auto;
  padding: 16px 18px 28px;
}

.error {
  margin: 12px 18px 0;
  padding: 9px 12px;
  border-radius: 9px;
  background: var(--danger-bg);
  color: var(--danger);
  font-size: 13px;
}

.hint,
.empty {
  margin: 0 0 12px;
  font-size: 13px;
  line-height: 1.45;
  color: var(--muted);
}

h3 {
  margin: 22px 0 8px;
  font-size: 13px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--text-2);
}

.periodo {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  font-size: 13px;
  color: var(--text-2);
}

.bajar {
  margin-left: auto;
}

.check {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 14px;
  font-size: 13px;
  color: var(--text-2);
  cursor: pointer;
}

.check input {
  padding: 0;
}

.nota {
  margin-top: 10px;
}

select,
input {
  background: var(--panel-2);
  color: var(--text);
  border: 1px solid var(--border-strong);
  border-radius: 9px;
  padding: 7px 10px;
  font: inherit;
  font-size: 14px;
}

.stats {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 8px;
}

.stats div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--panel-2);
}

.stats div.alerta {
  border-color: var(--danger);
}

.stats div.vivo {
  border-color: var(--ok, #2e9e5b);
}

.activos {
  margin-top: 14px;
}

.activos th {
  white-space: nowrap;
  overflow-wrap: normal;
}

.estado {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  color: var(--text-2);
}

.estado i {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--border-strong);
}

.estado.en_linea {
  color: var(--text);
}

.estado.en_linea i {
  background: var(--ok, #2e9e5b);
}

.estado.hoy i {
  background: var(--accent);
}

.estado.inactivo {
  color: var(--muted);
}

.marca {
  display: inline-block;
  white-space: nowrap;
  margin-left: 6px;
  padding: 1px 6px;
  border: 1px solid var(--border-strong);
  border-radius: 6px;
  font-size: 10px;
  color: var(--muted);
}

.marca.mal {
  border-color: var(--danger);
  color: var(--danger);
}

.marca.rol {
  border-color: var(--accent);
  color: var(--accent);
}

button.mini {
  padding: 3px 8px;
  font-size: 12px;
  white-space: nowrap;
}

.hint-celda {
  font-size: 12px;
  color: var(--muted);
}

.stats strong {
  font-size: 17px;
  color: var(--text);
}

.stats span {
  font-size: 11px;
  color: var(--muted);
}

.datos {
  margin: 0 0 14px;
  padding-left: 18px;
  font-size: 13px;
  line-height: 1.55;
  color: var(--text-2);
}

.datos b {
  font-weight: 600;
  color: var(--text);
}

.lista li.falsa {
  opacity: 0.65;
}

button.enlace {
  margin-left: 6px;
  padding: 0;
  border: 0;
  background: none;
  color: var(--accent);
  font: inherit;
  font-size: 11px;
  text-decoration: underline;
  cursor: pointer;
}

.dias {
  display: flex;
  align-items: flex-end;
  gap: 4px;
  height: 120px;
  padding-bottom: 18px;
  overflow-x: auto;
}

.dia {
  position: relative;
  display: flex;
  flex: 0 0 26px;
  flex-direction: column;
  align-items: center;
  justify-content: flex-end;
  height: 100%;
}

.dia.mes {
  flex-basis: 40px;
}

.barra {
  width: 100%;
  min-width: 14px;
  border-radius: 4px 4px 0 0;
  background: var(--accent);
  opacity: 0.75;
}

.dia .n {
  font-size: 10px;
  line-height: 14px;
  color: var(--muted);
}

.dia .f {
  position: absolute;
  bottom: -18px;
  font-size: 9px;
  color: var(--muted);
  white-space: nowrap;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

th,
td {
  padding: 7px 8px;
  border-bottom: 1px solid var(--border);
  text-align: left;
  color: var(--text);
  overflow-wrap: anywhere;
}

th {
  font-size: 11px;
  font-weight: 600;
  color: var(--muted);
}

.num {
  text-align: right;
}

.lista {
  margin: 0;
  padding: 0;
  list-style: none;
}

.lista li {
  padding: 8px 0;
  border-bottom: 1px solid var(--border);
  font-size: 13px;
  color: var(--text);
  overflow-wrap: anywhere;
}

.meta {
  display: block;
  font-size: 11px;
  color: var(--muted);
}

.alta {
  display: flex;
  gap: 8px;
  margin-bottom: 14px;
}

.alta input {
  flex: 1;
  min-width: 0;
}

.bloqueo {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--panel-2);
  font-size: 14px;
  color: var(--text);
}

.bloqueo.vigente {
  border-color: var(--danger);
}

button {
  flex-shrink: 0;
  background: var(--accent);
  color: var(--accent-text);
  border: 1px solid transparent;
  border-radius: 9px;
  padding: 7px 13px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

button:hover {
  filter: brightness(0.95);
}

button:disabled {
  opacity: 0.5;
  cursor: default;
}

button.ghost,
button.icon {
  background: transparent;
  color: var(--text-2);
  border-color: var(--border-strong);
  font-weight: 500;
}

button.icon {
  display: flex;
  padding: 6px;
  border-color: transparent;
}

button.ghost:hover,
button.icon:hover {
  background: var(--hover);
  filter: none;
}

.panel-enter-active,
.panel-leave-active {
  transition: opacity var(--dur-2) var(--ease);
}

.panel-enter-active .panel,
.panel-leave-active .panel {
  transition: transform var(--dur-2) var(--ease);
}

.panel-enter-from,
.panel-leave-to {
  opacity: 0;
}

.panel-enter-from .panel,
.panel-leave-to .panel {
  transform: translateX(24px);
}

@media (max-width: 640px) {
  .panel {
    max-width: none;
    border-left: none;
  }

  .stats {
    grid-template-columns: repeat(2, 1fr);
  }

  .alta {
    flex-direction: column;
  }
}

@media (prefers-reduced-motion: reduce) {
  .panel-enter-active,
  .panel-leave-active,
  .panel-enter-active .panel,
  .panel-leave-active .panel {
    transition: none;
  }
}
</style>
