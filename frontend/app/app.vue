<script setup lang="ts">
import type { Chat, ChatMessage } from '~/composables/useChats'
import type { Cifra } from '~/components/HomeStats.vue'
import type { Topic } from '~/components/HomeTopics.vue'


// Portada: una tarjeta por tema con preguntas listas para enviar, y las herramientas
const topics: Topic[] = [
  {
    title: 'Recepción',
    items: [
      { label: 'Kilos recibidos esta semana', question: 'Kilos recibidos esta semana' },
      { label: 'Productores con más kilos', question: 'Productores con más kilos esta temporada' }
    ]
  },
  {
    title: 'Proceso',
    items: [
      { label: 'Kilos procesados por variedad', question: 'Kilos procesados por variedad' },
      { label: 'Rendimiento de exportación', question: 'Rendimiento de exportación por productor' }
    ]
  },
  {
    title: 'Packing',
    items: [
      { label: 'Cajas embaladas por calibre', question: 'Cajas embaladas por calibre' },
      { label: 'Pallets por categoría', question: 'Pallets por categoría' }
    ]
  },
  {
    title: 'Existencia',
    items: [
      { label: 'Fruta en planta por variedad', question: 'Existencia en planta por variedad' },
      { label: 'Avance de las cerezas', question: '¿Cuál es el avance de las cerezas?' }
    ]
  },
  {
    title: 'Envases',
    items: [
      { label: 'Saldo por productor', question: 'Saldo de envases por productor' },
      { label: 'Devueltos este mes', question: 'Envases devueltos este mes' }
    ]
  },
  {
    title: 'Herramientas',
    items: [
      { label: 'Elegir un rango de fechas', tool: 'dates' },
      { label: 'Comparar dos cosas', tool: 'compare' }
    ]
  }
]

const {
  chats, activeChat, activeId, sidebarOpen, ready,
  load, flush, reset, newChat, goHome, selectChat, renameChat, deleteChat, isBusy, stop,
  ask, canRedo, regenerate, resend, askEndpoint, loadMore, fetchDateRange, fetchCatalogs, exportTable, rate, PAGE_SIZE
} = useChats()
const { theme, init: initTheme, toggle: toggleTheme } = useTheme()
const { canInstall, install } = usePwaInstall()

// Sesión (cookie del backend, validada contra sistuniche)
const { session, checked, init: initAuth, logout } = useAuth()
const { confirm, choose } = useConfirm()
// Solicitudes a Tuniche y sus respuestas (el flujo de vuelta)
const solicitudes = useSolicitudes()
const adminOpen = ref(false)
const userName = computed(() => session.value?.name ?? '')
// En el saludo, solo el nombre de pila y sin gritar: sistuniche lo entrega en mayúsculas
const firstName = computed(() => {
  const nombre = userName.value.trim().split(/\s+/)[0] ?? ''
  return nombre ? nombre.charAt(0).toLocaleUpperCase('es') + nombre.slice(1).toLocaleLowerCase('es') : ''
})

// Cifras de la portada (recibido hoy, temporada, existencia, avance). Si no llegan, la portada va sin ellas
const { public: { apiBase } } = useRuntimeConfig()
const inicio = ref<{ cifras: Cifra[], actualizado: string }>({ cifras: [], actualizado: '' })
async function cargarInicio() {
  try {
    inicio.value = await $fetch<{ cifras: Cifra[], actualizado: string }>('/api/inicio', { baseURL: apiBase })
  } catch {
    // sin cifras: se conserva lo que hubiera
  }
}

// Saludo según la hora del día
const greeting = computed(() => {
  const hour = new Date().getHours()
  if (hour < 12) return 'Buenos días'
  if (hour < 20) return 'Buenas tardes'
  return 'Buenas noches'
})

const scroller = ref<HTMLElement>()
const input = ref<{ focus: () => void }>()
const dateLimits = ref<{ min: string, max: string } | null>(null)
const compareOptions = ref<string[]>([])
const exportingId = ref<string | null>(null)

// Pantallas chicas: los tags no caben en una fila, así que se muestran a pedido
const isNarrow = ref(false)
const tagsOpen = ref(false)
const showTags = computed(() => !isNarrow.value || tagsOpen.value)

let narrowQuery: MediaQueryList | undefined
function updateNarrow() {
  isNarrow.value = !!narrowQuery?.matches
  if (!isNarrow.value) tagsOpen.value = false
}
onMounted(() => {
  narrowQuery = window.matchMedia('(max-width: 768px)')
  updateNarrow()
  narrowQuery.addEventListener('change', updateNarrow)
})
onBeforeUnmount(() => narrowQuery?.removeEventListener('change', updateNarrow))

const chat = computed(() => activeChat.value)
const busy = computed(() => isBusy(chat.value))
const hasMessages = computed(() => !!chat.value?.messages.length)
// El chat más reciente con conversación, para retomarlo desde la portada
const lastChat = computed(() => chats.value.find(c => c.messages.length && c.id !== activeId.value) ?? null)
const busyIds = computed(() => chats.value.filter(c => isBusy(c)).map(c => c.id))
const lastTableMsg = computed(() => [...(chat.value?.messages ?? [])].reverse().find(m => m.table))

// Sugerencias dentro de un chat: hasta cinco preguntas, las que este usuario más repite (si aún no
// tiene historia, una por tema). Se renuevan al terminar cada respuesta.
const sugeridas = ref<{ question: string, propia: boolean }[]>([])
async function cargarSugerencias() {
  try {
    const r = await $fetch<{ sugerencias: { question: string, propia: boolean }[] }>('/api/sugerencias', { baseURL: apiBase })
    sugeridas.value = r.sugerencias
  } catch {
    // sin sugerencias nuevas: se conservan las que hubiera
  }
}
// No se sugiere lo que ya se preguntó en este chat
const sugerenciasChat = computed(() => {
  const hechas = new Set((chat.value?.messages ?? []).filter(m => m.role === 'user').map(m => (m.text ?? '').trim().toLowerCase()))
  return sugeridas.value.filter(s => !hechas.has(s.question.trim().toLowerCase())).slice(0, 5)
})
watch(busy, (ocupado, antes) => {
  if (antes && !ocupado) cargarSugerencias()
})

onMounted(async () => {
  initTheme()
  // Los chats son del usuario: se cargan cuando se sabe quién entró (ver watch de session)
  await initAuth()
  scrollToBottom(false)
  input.value?.focus()
})

// Al entrar (o al recuperar la sesión): cargar los chats de ese usuario, ir al final y enfocar el input.
// Al salir o vencer la sesión: sacar de la memoria los chats del usuario anterior.
watch(session, async (s) => {
  if (!s) {
    reset()
    solicitudes.olvidar()
    adminOpen.value = false
    return
  }
  solicitudes.vigilar()
  cargarInicio()
  cargarSugerencias()
  // Al ingresar, recargar o volver a abrir la app se parte en la pantalla principal
  await load(s.rut)
  scrollToBottom(false)
  nextTick(() => input.value?.focus())
})

async function signOut() {
  const ok = await confirm({
    title: '¿Cerrar sesión?',
    message: 'Volverás a la pantalla de ingreso. Tus chats quedan guardados en tu cuenta.',
    confirmText: 'Cerrar sesión'
  })
  if (!ok) return
  // Sube lo que falte antes de cerrar: después de salir ya no hay sesión para guardar
  await flush()
  logout()
}

// Al cambiar de chat: ir al final de la conversación y enfocar el input
watch(activeId, () => {
  scrollToBottom(false)
  nextTick(() => input.value?.focus())
})

// Al enviar una pregunta, la vista se queda en ese intercambio: la pregunta arriba y la respuesta
// creciendo hacia abajo. Así el texto que se va escribiendo se ve aunque después llegue una tabla larga.
// Si el usuario mueve la vista, deja de seguirlo hasta la próxima pregunta.
let pinned = true
let autoTarget = 0
let autoUntil = 0

async function scrollToTurn(smooth = true) {
  await nextTick()
  const el = scroller.value
  if (!el) return
  const questions = el.querySelectorAll<HTMLElement>('.msg.user')
  const last = questions[questions.length - 1]
  const top = last
    ? el.scrollTop + last.getBoundingClientRect().top - el.getBoundingClientRect().top - 16
    : el.scrollHeight
  autoTarget = Math.max(0, Math.min(top, el.scrollHeight - el.clientHeight))
  autoUntil = Date.now() + (smooth ? 700 : 150)
  el.scrollTo({ top: autoTarget, behavior: smooth ? 'smooth' : 'auto' })
}

watch(() => chat.value?.messages.length, () => {
  pinned = true
  scrollToTurn()
})

// Mientras la respuesta llega (y al terminar), se mantiene la pregunta arriba
watch(() => {
  const last = chat.value?.messages.at(-1)
  return [last?.loading, last?.status, (last?.answer?.lead?.length ?? 0) + (last?.text?.length ?? 0), !!last?.table]
}, () => {
  if (pinned) scrollToTurn(false)
})

// Flecha "ir al final": aparece cuando el usuario sube en la conversación
const awayFromBottom = ref(false)
function onMessagesScroll() {
  const el = scroller.value
  if (!el) return
  awayFromBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight > 160
  // Un movimiento que no hizo la app es del usuario: se deja de seguir la respuesta
  if (Date.now() > autoUntil && Math.abs(el.scrollTop - autoTarget) > 40) pinned = false
}
watch(activeId, () => (awayFromBottom.value = false))

function startNewChat() {
  newChat()
  cargarInicio()
  nextTick(() => input.value?.focus())
}

function goToHome() {
  goHome()
  cargarInicio()
  nextTick(() => input.value?.focus())
}

// Una pregunta de la portada (cifra o tarjeta): parte sin filtros de preguntas anteriores
function askFromHome(question: string) {
  const c = chat.value
  if (c && !busy.value) ask(c, question, true, [], 'sugerida')
}

function useTool(tool: 'dates' | 'compare') {
  const c = chat.value
  if (!c || busy.value) return
  if (tool === 'dates') openDateForm(c)
  else openCompareForm(c)
}

async function scrollToBottom(smooth = true) {
  await nextTick()
  scroller.value?.scrollTo({ top: scroller.value.scrollHeight, behavior: smooth ? 'smooth' : 'auto' })
}

function send() {
  const c = chat.value
  if (!c || busy.value) return
  const text = c.draft.trim()
  const files = c.attachments ?? []
  if (!text && !files.length) return
  c.draft = ''
  c.attachments = []
  // Corrigiendo la última pregunta: la nueva reemplaza a la anterior y a su respuesta
  if (c.editing && text) return resend(c, text)
  c.editing = false
  ask(c, text, false, files)
}

// ---------- editar la última pregunta y regenerar su respuesta ----------

const redoable = computed(() => canRedo(chat.value))

function isLastBot(msg: ChatMessage) {
  return msg.role === 'bot' && chat.value?.messages.at(-1)?.id === msg.id
}

// Deja una observación sobre una respuesta: el formulario parte con la pregunta y lo que se respondió
function observar(msg: ChatMessage) {
  const mensajes = chat.value?.messages ?? []
  const i = mensajes.findIndex(m => m.id === msg.id)
  const pregunta = mensajes.slice(0, i).reverse().find(m => m.role === 'user')?.text
  solicitudes.nueva({
    referencia: {
      pregunta,
      titulo: msg.answer?.title ?? 'Respuesta del chat',
      filtros: msg.answer?.filters,
      resumen: (msg.answer?.lead ?? msg.text ?? '').slice(0, 280),
      ref: msg.ref
    }
  })
}

function startEdit() {
  const c = chat.value
  if (!c?.lastTurn || !redoable.value) return
  c.editing = true
  c.draft = c.lastTurn.question
  nextTick(() => input.value?.focus())
}

function cancelEdit() {
  const c = chat.value
  if (!c) return
  c.editing = false
  c.draft = ''
}

function redo() {
  const c = chat.value
  if (c && redoable.value) regenerate(c)
}

// Una sugerencia del chat: parte sin los filtros de preguntas anteriores, como una pregunta nueva
function useSuggestion(question: string) {
  const c = chat.value
  if (!c || busy.value) return
  // En pantallas chicas las sugerencias se vuelven a ocultar después de elegir una
  if (isNarrow.value) tagsOpen.value = false
  ask(c, question, true, [], 'sugerida')
}

async function download(msg: ChatMessage) {
  if (exportingId.value || !msg.table) return
  let scope: 'all' | 'shown' = 'all'
  const t = msg.table
  // Si la tabla no muestra todas sus filas, se pregunta qué exportar
  if (t.page && t.rows.length < t.total) {
    const fmt = (n: number) => n.toLocaleString('es-CL')
    const choice = await choose({
      title: '¿Qué quieres exportar?',
      message: `La tabla muestra ${fmt(t.rows.length)} de ${fmt(t.total)} registros.`,
      choices: [
        {
          value: 'shown',
          label: `Solo los mostrados (${fmt(t.rows.length)})`,
          hint: 'Las filas cargadas en el chat. Se descarga al instante.'
        },
        {
          value: 'all',
          label: `Todos los registros (${fmt(t.total)})`,
          hint: 'La tabla completa desde la base de datos. Puede tardar unos segundos.'
        }
      ]
    })
    if (!choice) return
    scope = choice as 'all' | 'shown'
  }
  exportingId.value = msg.id
  try {
    await exportTable(msg, scope)
  } catch {
    window.alert('No se pudo generar el Excel. Intenta de nuevo en unos minutos.')
  } finally {
    exportingId.value = null
  }
}

// El PDF lleva la respuesta tal como se ve en el chat: texto, cifras y las filas mostradas
async function downloadPdf(msg: ChatMessage) {
  if (exportingId.value || !msg.table) return
  exportingId.value = msg.id
  try {
    await exportTable(msg, 'shown', 'pdf')
  } catch {
    window.alert('No se pudo generar el PDF. Intenta de nuevo en unos minutos.')
  } finally {
    exportingId.value = null
  }
}

// ---------- formulario de fechas ----------

function shift(iso: string, days: number) {
  const d = new Date(`${iso}T00:00:00`)
  d.setDate(d.getDate() + days)
  return d.toISOString().slice(0, 10)
}

async function openDateForm(c: Chat) {
  c.compareForm = null
  if (!dateLimits.value) {
    try {
      dateLimits.value = await fetchDateRange()
    } catch {
      dateLimits.value = null
    }
  }
  if (!c.dateForm) {
    // Por defecto: los últimos 30 días con datos
    const hasta = dateLimits.value?.max ?? new Date().toISOString().slice(0, 10)
    const desde = shift(hasta, -30)
    c.dateForm = {
      desde: dateLimits.value && desde < dateLimits.value.min ? dateLimits.value.min : desde,
      hasta
    }
  }
}

function toDisplay(iso: string) {
  const [y, m, d] = iso.split('-')
  return `${d}-${m}-${y}`
}

function submitDates() {
  const c = chat.value
  if (!c?.dateForm) return
  const { desde, hasta } = c.dateForm
  c.dateForm = null
  ask(c, `Kilos por planta entre ${toDisplay(desde)} y ${toDisplay(hasta)}`, true, [], 'formulario')
}

// ---------- formulario de comparación ----------

async function loadCompareOptions() {
  if (compareOptions.value.length) return
  try {
    const cats = await fetchCatalogs()
    compareOptions.value = [
      ...(cats.Especie ?? []).map(v => v.toLowerCase()),
      ...(cats.Meses ?? []),
      ...(cats.Facilitie ?? []),
      ...(cats.Productor ?? []),
      ...(cats.Variedad ?? [])
    ]
  } catch {
    compareOptions.value = []
  }
}

function openCompareForm(c: Chat) {
  c.dateForm = null
  c.compareForm ??= { a: '', b: '', por: '' }
  loadCompareOptions()
}

function submitCompare() {
  const c = chat.value
  const f = c?.compareForm
  if (!c || !f) return
  const por = f.por ? ` por ${f.por === 'dia' ? 'día' : f.por === 'facility' ? 'planta' : f.por}` : ''
  c.compareForm = null
  ask(c, `Comparar ${f.a.trim()} vs ${f.b.trim()}${por}`, true, [], 'formulario')
}

// Si un formulario quedó abierto en un chat guardado, carga lo que necesita
watch(() => chat.value?.dateForm, (form) => {
  if (form && !dateLimits.value) fetchDateRange().then(r => (dateLimits.value = r)).catch(() => {})
})
watch(() => chat.value?.compareForm, (form) => {
  if (form) loadCompareOptions()
})
</script>

<template>
  <LoginScreen v-if="checked && !session" :theme="theme" @toggle-theme="toggleTheme" />

  <div v-else-if="session && ready && chat" class="layout">
    <ChatSidebar
      :chats="chats"
      :active-id="activeId"
      :open="sidebarOpen"
      :busy-ids="busyIds"
      :theme="theme"
      :can-install="canInstall"
      :user-name="userName"
      :requests-badge="solicitudes.pendientes.value"
      :is-admin="!!session?.admin"
      @requests="solicitudes.abrir()"
      @admin="adminOpen = true"
      @toggle="sidebarOpen = !sidebarOpen"
      @new="newChat"
      @home="goToHome"
      @select="selectChat"
      @rename="renameChat"
      @theme="toggleTheme"
      @install="install"
      @logout="signOut"
      @delete="deleteChat"
    />

    <main class="screen" :class="{ 'has-messages': hasMessages }">
      <button class="menu-btn" title="Abrir historial" @click="sidebarOpen = true">
        <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8">
          <path d="M4 7h16M4 12h16M4 17h16" />
        </svg>
      </button>

      <!-- Nuevo chat (celular): mismo botón flotante, en la esquina superior derecha -->
      <button class="menu-btn new-chat-btn" title="Nuevo chat" aria-label="Nuevo chat" @click="startNewChat">
        <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M11 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5" />
          <path d="M18.4 2.6a2 2 0 0 1 2.8 2.8L12 14.6 8.5 15.5l.9-3.5z" />
        </svg>
      </button>

      <section v-if="hasMessages" ref="scroller" class="messages" @scroll.passive="onMessagesScroll">
        <!-- Los mensajes nuevos entran deslizándose; al cambiar de chat (otra key) no se animan -->
        <TransitionGroup :key="activeId ?? ''" name="msg" tag="div" class="messages-inner">
          <div v-for="msg in chat.messages" :key="msg.id" class="msg" :class="msg.role">
            <div class="bubble" :class="{ error: msg.error, wide: msg.table || msg.answer || (msg.loading && msg.role === 'bot') }">
              <!-- Esperando: en qué va y el esqueleto de la tarjeta (reserva el espacio: al llegar la respuesta
                   no salta todo). Cuando empieza a llegar la respuesta, se muestra -->
              <div v-if="msg.loading && !msg.table && !msg.answer && !msg.text" class="esqueleto" aria-busy="true">
                <span class="typing">
                  <i /><i /><i />
                  <span class="typing-status">{{ msg.status || 'Entendiendo la pregunta…' }}</span>
                </span>
                <span class="esq-linea larga" />
                <span class="esq-linea" />
                <span class="esq-tarjetas"><i /><i /><i /><i /></span>
              </div>
              <template v-else>
                <!-- Ya están las cifras y el modelo está redactando: se avisa en una línea, sin mover nada -->
                <span v-if="msg.loading && msg.answer && msg.status" class="redactando">
                  <i /><i /><i /> {{ msg.status }}
                </span>
                <ChatAnswer
                  v-if="msg.answer"
                  :answer="msg.answer"
                  :streaming="msg.loading && !msg.table?.page"
                  :disabled="busy"
                  @ask="question => !busy && ask(chat, question, false, [], 'sugerida')"
                >
                  <ResultTable
                    v-if="msg.table"
                    :table="msg.table"
                    :loading="msg.loading"
                    :exporting="exportingId === msg.id"
                    :page-size="PAGE_SIZE"
                    @more="loadMore(chat, msg)"
                    @export="download(msg)"
                    @pdf="downloadPdf(msg)"
                  />
                </ChatAnswer>
                <!-- Mensajes guardados antes de las respuestas ordenadas -->
                <div v-else class="plain">
                  <!-- Adjuntos del mensaje: fotos en miniatura y documentos descargables -->
                  <div v-if="msg.attachments?.length" class="msg-files">
                    <template v-for="f in msg.attachments" :key="f.id">
                      <a
                        v-if="f.kind === 'image' && f.dataUrl"
                        class="msg-photo"
                        :href="f.dataUrl"
                        :download="f.name"
                        :title="'Descargar ' + f.name"
                      >
                        <img :src="f.dataUrl" :alt="f.name">
                      </a>
                      <component
                        :is="f.dataUrl ? 'a' : 'span'"
                        v-else
                        class="msg-doc"
                        :href="f.dataUrl"
                        :download="f.dataUrl ? f.name : undefined"
                        :title="f.dataUrl ? 'Descargar ' + f.name : f.name"
                      >
                        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                          <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
                          <path d="M14 3v5h5" />
                        </svg>
                        <span class="msg-doc-name">{{ f.name }}</span>
                      </component>
                    </template>
                  </div>
                  <RichText v-if="msg.text && msg.role === 'bot' && !msg.error" :text="msg.text" :streaming="msg.loading" />
                  <p v-else-if="msg.text" class="text">{{ msg.text }}</p>
                  <ResultTable
                    v-if="msg.table"
                    :table="msg.table"
                    :loading="msg.loading"
                    :exporting="exportingId === msg.id"
                    :page-size="PAGE_SIZE"
                    @more="loadMore(chat, msg)"
                    @export="download(msg)"
                    @pdf="downloadPdf(msg)"
                  />
                </div>
                <p v-if="msg.stopped && (msg.answer || msg.table)" class="msg-stopped">Detuviste esta respuesta: puede estar incompleta.</p>
                <!-- Valoración de la respuesta: alimenta el registro de qué se responde bien y qué no -->
                <div v-if="msg.role === 'bot' && !msg.loading && !msg.error && (msg.answer?.stats?.length || msg.table)" class="msg-rate">
                  <span>¿Te sirvió?</span>
                  <button type="button" :class="{ on: msg.rating === 1 }" title="Me sirvió" aria-label="Me sirvió" @click="rate(chat, msg, 1)">
                    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <path d="M7 11v9H4a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1zM7 11l4-8a2.5 2.5 0 0 1 2.5 2.5V9h5.2a2 2 0 0 1 2 2.3l-1.2 7A2 2 0 0 1 17.5 20H7" />
                    </svg>
                  </button>
                  <button type="button" :class="{ on: msg.rating === -1 }" title="No me sirvió" aria-label="No me sirvió" @click="rate(chat, msg, -1)">
                    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <path d="M17 13V4h3a1 1 0 0 1 1 1v7a1 1 0 0 1-1 1zM17 13l-4 8a2.5 2.5 0 0 1-2.5-2.5V15H5.300a2 2 0 0 1-2-2.3l1.2-7A2 2 0 0 1 6.500 4H17" />
                    </svg>
                  </button>
                  <button v-if="msg.rating === -1" type="button" class="why" @click="observar(msg)">Cuéntanos qué falló</button>
                </div>
                <!-- Bajo la última respuesta: corregir la pregunta o pedir la respuesta de nuevo -->
                <div v-if="isLastBot(msg) && redoable && !chat.editing" class="msg-actions">
                  <button type="button" title="Corregir la última pregunta" @click="startEdit">
                    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z" />
                    </svg>
                    Editar pregunta
                  </button>
                  <button type="button" title="Pedir la respuesta de nuevo" @click="redo">
                    <svg data-girar viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <path d="M3 12a9 9 0 0 1 15.5-6.2L21 8M21 3v5h-5M21 12a9 9 0 0 1-15.5 6.2L3 16M3 21v-5h5" />
                    </svg>
                    Regenerar
                  </button>
                  <button type="button" title="Avisar a Tuniche que algo de esta respuesta no calza" @click="observar(msg)">
                    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <path d="M4 5h16a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-7l-5 4v-4H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z" />
                    </svg>
                    Enviar observación
                  </button>
                </div>
              </template>
            </div>
          </div>
        </TransitionGroup>
      </section>

      <div class="composer" :class="{ typing: !!chat.draft.trim() }">
        <Transition name="scroll-down">
          <button
            v-if="hasMessages && awayFromBottom"
            type="button"
            class="scroll-down"
            title="Ir al último mensaje"
            aria-label="Ir al último mensaje"
            @click="scrollToBottom()"
          >
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 5v14M5 12l7 7 7-7" />
            </svg>
          </button>
        </Transition>

        <div v-if="!hasMessages" class="intro">
          <!-- Logo según el tema (letras blancas en oscuro, negras en claro) -->
          <div class="intro-logo" role="img" aria-label="Tuniche">
            <img :class="{ visible: theme === 'dark' }" src="/logo-dark.png" alt="">
            <img :class="{ visible: theme === 'light' }" src="/logo-light.png" alt="">
          </div>
          <p class="greeting">{{ greeting }}<template v-if="firstName">, {{ firstName }}</template></p>
          <h1 class="hello">{{ inicio.cifras.length ? 'Así va la fruta hoy' : '¿Qué quieres saber de la fruta?' }}</h1>
        </div>

        <HomeStats v-if="!hasMessages && inicio.cifras.length" :cifras="inicio.cifras" :disabled="busy" @ask="askFromHome" />

        <DateRangeForm
          v-if="chat.dateForm"
          v-model="chat.dateForm"
          title="Recepción por planta entre fechas"
          :min="dateLimits?.min"
          :max="dateLimits?.max"
          :disabled="busy"
          @submit="submitDates"
          @cancel="chat.dateForm = null"
        />

        <CompareForm
          v-if="chat.compareForm"
          v-model="chat.compareForm"
          :options="compareOptions"
          :disabled="busy"
          @submit="submitCompare"
          @cancel="chat.compareForm = null"
        />

        <!-- Con conversación: sobre el input, hasta cinco sugerencias según lo que este usuario suele preguntar.
             En pantallas chicas se ocultan y se abren con el botón de listado del input. -->
        <Transition name="tags">
          <SuggestionBar
            v-if="hasMessages && showTags && sugerenciasChat.length"
            :items="sugerenciasChat"
            :disabled="busy"
            @use="useSuggestion"
          />
        </Transition>

        <!-- Aviso de que lo que se escriba reemplaza a la última pregunta -->
        <div v-if="chat.editing" class="editing-bar">
          <!-- El botón va a la izquierda: a la derecha flota el botón de adjuntar del input -->
          <button type="button" @click="cancelEdit">Cancelar</button>
          <span>Editando tu última pregunta: al enviar, reemplaza a la anterior y a su respuesta.</span>
        </div>

        <ChatInput
          ref="input"
          v-model="chat.draft"
          v-model:attachments="chat.attachments"
          :disabled="busy"
          :running="busy"
          :placeholder="isNarrow ? 'Escribe tu pregunta' : 'Por ejemplo: kilos de cerezas esta semana'"
          @submit="send"
          @stop="stop(chat)"
        >
          <template #start>
            <button
              v-if="isNarrow && hasMessages"
              type="button"
              class="tags-toggle"
              :class="{ active: tagsOpen }"
              :aria-expanded="tagsOpen"
              :title="tagsOpen ? 'Ocultar sugerencias' : 'Mostrar sugerencias'"
              @click.stop="tagsOpen = !tagsOpen"
            >
              <svg v-if="!tagsOpen" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                <path d="M9 6h11M9 12h11M9 18h11" />
                <circle cx="4.5" cy="6" r="1" fill="currentColor" />
                <circle cx="4.5" cy="12" r="1" fill="currentColor" />
                <circle cx="4.5" cy="18" r="1" fill="currentColor" />
              </svg>
              <svg v-else viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
            </button>
          </template>
        </ChatInput>

        <!-- Portada: temas con preguntas listas, y debajo cómo retomar lo último -->
        <template v-if="!hasMessages">
          <HomeTopics :topics="topics" :narrow="isNarrow" :disabled="busy" @ask="askFromHome" @tool="useTool" />
          <div v-if="lastChat || (inicio.cifras.length && inicio.actualizado)" class="home-foot">
            <button v-if="lastChat" type="button" class="resume" :title="'Volver a: ' + lastChat.title" @click="selectChat(lastChat.id)">
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2" />
              </svg>
              <span>Continuar: {{ lastChat.title }}</span>
            </button>
            <span v-if="inicio.cifras.length && inicio.actualizado" class="updated">Cifras del {{ inicio.actualizado }}</span>
          </div>
        </template>
      </div>
    </main>

    <SolicitudesPanel />
    <AdminPanel v-if="session?.admin" :open="adminOpen" @close="adminOpen = false" />
    <ConfirmDialog />
  </div>
</template>

<style>
/* Movimiento: curvas y tiempos compartidos por toda la app */
:root {
  /* Colores de la marca Tuniche */
  --tuniche-negro: #231f20;
  --tuniche-rojo: #e32428;
  --tuniche-verde: #46a94c;
  --tuniche-blanco: #ffffff;
  /* Frena suave al llegar: los elementos se deslizan y se asientan sin golpe */
  --ease: cubic-bezier(0.22, 1, 0.36, 1);
  /* Acelera y frena suave: para fundidos largos (tema, logos) */
  --ease-io: cubic-bezier(0.65, 0, 0.35, 1);
  --dur-1: 0.28s; /* hover y pulsaciones */
  --dur-2: 0.5s;  /* aparecer y desaparecer */
  --dur-3: 0.8s;  /* entradas de pantalla */
  --dur-theme: 0.25s; /* cambio de tema claro/oscuro */
  /* Rebote leve: para lo que "salta" a la vista (píldoras, puntos) */
  --ease-pop: cubic-bezier(0.34, 1.56, 0.64, 1);
  --paso: 45ms; /* desfase entre elementos de una misma lista */
}

/* Animaciones compartidas (los componentes las usan por nombre).
   Las listas usan --i (posición) para entrar en cascada: calc(min(var(--i), 12) * var(--paso)) */
@keyframes mv-subir {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: none; }
}

@keyframes mv-aparecer {
  from { opacity: 0; }
  to { opacity: 1; }
}

@keyframes mv-pop {
  from { opacity: 0; transform: scale(0.9); }
  to { opacity: 1; transform: none; }
}

@keyframes mv-crecer {
  from { transform: scaleX(0); }
  to { transform: none; }
}

@keyframes mv-deslizar {
  from { opacity: 0; transform: translateX(-10px); }
  to { opacity: 1; transform: none; }
}

/* Quien pidió menos movimiento en su sistema no ve animaciones (solo cambios instantáneos) */
@media (prefers-reduced-motion: reduce) {
  *,
  *::before,
  *::after {
    animation-duration: 0.01ms !important;
    animation-delay: 0s !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
    transition-delay: 0s !important;
  }
}

/* Vidrio difuminado para botones que flotan sobre el contenido */
:root {
  --glass-bg: color-mix(in srgb, var(--panel) 55%, transparent);
  --glass-border: color-mix(in srgb, var(--text) 14%, transparent);
  --glass-blur: blur(18px) saturate(160%);
}

/* Tema oscuro (por defecto): grises suaves en vez de negro puro, para cansar menos la vista */
:root {
  color-scheme: dark;
  --bg: #1b1b1f;
  --sidebar-bg: #151518;
  --sidebar-border: #2a2a30;
  --panel: #232328;
  --panel-2: #29292f;
  --panel-sunken: #1f1f24;
  --field: #26262c;
  --chip-bg: #2d2d34;
  --chip-border: #3b3b43;
  --hover-soft: #202025;
  --hover: #313138;
  --hover-strong: #36363e;
  --item-active: #2b2b32;
  --row-alt: #27272d;
  --row-hover: #2f2f36;
  --row-line: #2e2e35;
  --border: #35353c;
  --border-2: #3f3f47;
  --border-strong: #4d4d56;
  --border-focus: #7d7d88;
  --text: #ececf0;
  --text-1: #e3e3e8;
  --text-1b: #dadae0;
  --text-2: #c3c3cb;
  --text-3: #b2b2bb;
  --muted: #8e8e98;
  --muted-2: #74747e;
  --text-faint: #5b5b64;
  --accent: #e2e2e7;
  --accent-text: #1b1b1f;
  --danger: #f0a8a8;
  --danger-border: #5c3333;
  --danger-bg: #352428;
  --ok: #86c98a;
  --glow-1: rgba(255, 255, 255, 0.03);
  --glow-2: rgba(0, 0, 0, 0.25);
  --glow-3: rgba(255, 255, 255, 0.06);
  --glow-4: rgba(0, 0, 0, 0.3);
  --backdrop: rgba(0, 0, 0, 0.5);
}

/* Cambio de tema: un solo fundido de toda la pantalla (ver useTheme.ts) */
::view-transition-old(root),
::view-transition-new(root) {
  animation-duration: var(--dur-theme);
  animation-timing-function: ease;
}

/* Tema claro */
:root[data-theme="light"] {
  color-scheme: light;
  --bg: #fff;
  --sidebar-bg: #f6f6f8;
  --sidebar-border: #e4e4e9;
  --panel: #f7f7f9;
  --panel-2: #fff;
  --panel-sunken: #f2f2f5;
  --field: #fff;
  --chip-bg: #f0f0f4;
  --chip-border: #dcdce3;
  --hover-soft: #ececf0;
  --hover: #eaeaef;
  --hover-strong: #e2e2e8;
  --item-active: #e6e6ec;
  --row-alt: #f7f7fa;
  --row-hover: #eeeef3;
  --row-line: #ececf1;
  --border: #e2e2e8;
  --border-2: #d6d6de;
  --border-strong: #c4c4cd;
  --border-focus: #6e6e78;
  --text: #111114;
  --text-1: #1c1c21;
  --text-1b: #26262c;
  --text-2: #3a3a42;
  --text-3: #4a4a53;
  --muted: #6b6b75;
  --muted-2: #85858f;
  --text-faint: #a8a8b1;
  --accent: #111114;
  --accent-text: #fff;
  --danger: #b42318;
  --danger-border: #f1c0bb;
  --danger-bg: #fdecea;
  --ok: #2e9e4f;
  --glow-1: rgba(0, 0, 0, 0.03);
  --glow-2: rgba(0, 0, 0, 0.06);
  --glow-3: rgba(0, 0, 0, 0.06);
  --glow-4: rgba(0, 0, 0, 0.08);
  --backdrop: rgba(0, 0, 0, 0.35);
}

html, body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif;
  /* Sin el rebote ni el "tirar para recargar" del celular sobre la app */
  overscroll-behavior: none;
}
</style>

<style scoped>
.layout {
  display: flex;
  /* Ocupa justo el alto visible (se achica con el teclado): la página nunca se desplaza entera */
  height: 100dvh;
  overflow: hidden;
}

.screen {
  position: relative;
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  /* Margen lateral: 20 px en el celular, crece con el ancho hasta 40 px */
  padding: 0 clamp(20px, 4vw, 40px);
  box-sizing: border-box;
}

.screen.has-messages {
  justify-content: flex-end;
  padding-bottom: 24px;
}

/* Botón flotante del menú (solo en pantallas chicas): queda sobre el contenido al hacer scroll */
.menu-btn {
  display: none;
  position: fixed;
  top: 12px;
  left: 12px;
  z-index: 15;
  align-items: center;
  justify-content: center;
  width: 44px;
  height: 44px;
  padding: 0;
  background: var(--glass-bg);
  -webkit-backdrop-filter: var(--glass-blur);
  backdrop-filter: var(--glass-blur);
  color: var(--text);
  border: 1px solid var(--glass-border);
  border-radius: 12px;
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.22);
  cursor: pointer;
  transition: transform var(--dur-1) var(--ease), box-shadow var(--dur-1) var(--ease);
}

.menu-btn:active {
  transform: scale(0.94);
}

.new-chat-btn {
  left: auto;
  right: 12px;
  /* Sin borde y con sombra solo hacia abajo (el desplazamiento negativo la esconde a los lados) */
  border: none;
  box-shadow: 0 10px 14px -8px rgba(0, 0, 0, 0.45);
}

.intro {
  margin-bottom: 8px;
  text-align: center;
  animation: intro-in var(--dur-3) var(--ease) both;
}

.intro-logo {
  display: grid;
  justify-content: center;
  margin-bottom: 18px;
}

.intro-logo img {
  grid-area: 1 / 1;
  height: 84px;
  width: auto;
  opacity: 0;
}

.intro-logo img.visible {
  opacity: 1;
}

.greeting {
  margin: 0 0 6px;
  font-size: 28px;
  font-weight: 600;
  color: var(--text);
}

.hello {
  margin: 0;
  font-size: 18px;
  font-weight: 500;
  color: var(--muted);
}

/* Pie de la portada: retomar el último chat y de cuándo son las cifras */
.home-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 24px;
  font-size: 12px;
  color: var(--muted);
}

.home-foot .updated {
  flex-shrink: 0;
  margin-left: auto;
}

.resume {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  padding: 4px 8px;
  background: transparent;
  border: 1px solid transparent;
  border-radius: 8px;
  color: var(--text-3);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}

.resume span {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.resume:hover {
  color: var(--text);
  border-color: var(--border-strong);
}

@keyframes intro-in {
  from { opacity: 0; transform: translateY(6px); }
  to { opacity: 1; transform: none; }
}

@media (prefers-reduced-motion: reduce) {
  .intro {
    animation: none;
  }
}

/* Mensajes */
.messages {
  flex: 1;
  width: 100%;
  overflow-y: auto;
  /* Difuminado: el contenido se desvanece al acercarse al borde superior y al input */
  -webkit-mask-image: linear-gradient(to bottom, transparent 0, #000 var(--fade-top), #000 calc(100% - 28px), transparent 100%);
  mask-image: linear-gradient(to bottom, transparent 0, #000 var(--fade-top), #000 calc(100% - 28px), transparent 100%);
  --fade-top: 20px;
}

.messages-inner {
  width: 100%;
  max-width: 960px;
  margin: 0 auto;
  box-sizing: border-box;
  padding: 24px 0 28px;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.msg {
  display: flex;
}

/* Entrada de mensajes: suben un poco y aparecen; la respuesta del bot llega con un leve retraso */
.msg-enter-active {
  transition: opacity var(--dur-2) var(--ease), transform var(--dur-2) var(--ease);
}

.msg-enter-from {
  opacity: 0;
  transform: translateY(12px);
}

.msg.bot.msg-enter-active {
  transition-delay: 0.08s;
}

@media (prefers-reduced-motion: reduce) {
  .msg-enter-active {
    transition: none;
  }
}

.msg.user {
  justify-content: flex-end;
}

.bubble {
  max-width: 75%;
  padding: 10px 14px;
  border-radius: 14px;
  line-height: 1.45;
  font-size: 15px;
  word-break: break-word;
}

.msg.user .bubble {
  background: var(--accent);
  color: var(--accent-text);
  border-bottom-right-radius: 4px;
}

/* La respuesta va libre sobre la página, sin burbuja ni borde (como un documento); solo tus mensajes van en burbuja */
.msg.bot .bubble {
  background: transparent;
  border: none;
  color: var(--text-1);
  padding: 4px 0;
}

.bubble.wide {
  max-width: 100%;
  min-width: 0;
}

.bubble.error {
  border-color: var(--danger-border);
  color: var(--danger);
}

.text {
  margin: 0;
  white-space: pre-wrap;
}

/* Respuesta ordenada: ocupa el ancho del chat aunque no traiga tabla */
.msg.bot .bubble.wide {
  width: 100%;
  box-sizing: border-box;
  padding: 4px 0 8px;
}

.msg.bot .bubble.error {
  padding-left: 12px;
  border-left: 3px solid var(--danger-border);
}

.plain {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

/* Adjuntos dentro de tu mensaje */
.msg-files {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
}

.msg-photo {
  display: block;
  width: 140px;
  height: 140px;
  border-radius: 10px;
  overflow: hidden;
}

.msg-photo img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.msg-doc {
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: 240px;
  padding: 8px 10px;
  border-radius: 10px;
  background: color-mix(in srgb, var(--accent-text) 10%, transparent);
  color: inherit;
  text-decoration: none;
}

.msg-doc-name {
  font-size: 13px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.typing {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 0;
}

.typing-status {
  margin-left: 8px;
  font-size: 13px;
  color: var(--muted);
}

/* Esqueleto mientras se entiende y se consulta: la forma de la tarjeta, con un brillo que pasa */
.esqueleto {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: min(560px, 100%);
}

.esq-linea,
.esq-tarjetas i {
  display: block;
  border-radius: 6px;
  background: linear-gradient(90deg, var(--panel-2) 0%, var(--border) 50%, var(--panel-2) 100%);
  background-size: 200% 100%;
  animation: brillo 1.4s ease-in-out infinite;
}

.esq-linea {
  height: 12px;
  width: 62%;
}

.esq-linea.larga {
  width: 88%;
}

.esq-tarjetas {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 8px;
  margin-top: 4px;
}

.esq-tarjetas i {
  height: 54px;
  border-radius: 10px;
}

@keyframes brillo {
  from { background-position: 100% 0; }
  to { background-position: -100% 0; }
}

@media (prefers-reduced-motion: reduce) {
  .esq-linea,
  .esq-tarjetas i {
    animation: none;
  }
}

/* "Redactando la respuesta…" sobre la tarjeta ya completa */
.redactando {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 8px;
  font-size: 12.5px;
  color: var(--muted);
}

.redactando i {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--muted);
  animation: latido 1.2s infinite ease-in-out;
}

.redactando i:nth-child(2) { animation-delay: 0.15s; }
.redactando i:nth-child(3) { animation-delay: 0.3s; margin-right: 6px; }

@keyframes latido {
  0%, 80%, 100% { opacity: 0.25; }
  40% { opacity: 1; }
}

/* Acciones bajo la última respuesta */
.msg-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

.msg-stopped {
  margin: 10px 0 0;
  font-size: 12px;
  color: var(--muted);
}

.msg-rate {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 10px;
  font-size: 12px;
  color: var(--muted);
}

.msg-rate button {
  display: inline-flex;
  align-items: center;
  background: transparent;
  color: var(--muted);
  border: 1px solid transparent;
  border-radius: 8px;
  padding: 4px 6px;
  font-size: 12px;
  cursor: pointer;
}

.msg-rate button:hover {
  color: var(--text-1b);
  border-color: var(--border-strong);
}

.msg-rate button.on {
  color: var(--text);
  background: var(--chip-bg);
  border-color: var(--border-strong);
}

.msg-rate .why {
  margin-left: 4px;
  text-decoration: underline;
}

.msg-actions button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: transparent;
  color: var(--muted);
  border: 1px solid transparent;
  border-radius: 8px;
  padding: 4px 8px;
  font-size: 12px;
  cursor: pointer;
}

.msg-actions button:hover {
  color: var(--text-1b);
  border-color: var(--border-strong);
}

/* Valoración y acciones: aparecen después de la respuesta; los botones responden al pasar y al pulsar */
.msg-rate,
.msg-actions,
.msg-stopped {
  animation: mv-aparecer var(--dur-2) var(--ease) 0.45s both;
}

.msg-rate button,
.msg-actions button {
  transition: color var(--dur-1) var(--ease), border-color var(--dur-1) var(--ease), background var(--dur-1) var(--ease), transform 0.15s var(--ease);
}

.msg-rate button svg,
.msg-actions button svg {
  transition: transform 0.3s var(--ease-pop);
}

.msg-rate button:hover svg {
  transform: translateY(-1px) rotate(-8deg) scale(1.1);
}

.msg-actions button:hover svg {
  transform: scale(1.12);
}

/* "Regenerar": el ícono da una vuelta al pasar */
.msg-actions button:hover svg[data-girar] {
  transform: rotate(180deg);
}

.msg-rate button:active,
.msg-actions button:active {
  transform: scale(0.94);
}

/* Al marcar 👍/👎 el ícono da un saltito */
.msg-rate button.on svg {
  animation: mv-pop 0.4s var(--ease-pop);
}

/* El esqueleto aparece suave y la respuesta lo reemplaza sin salto */
.esqueleto {
  animation: mv-aparecer 0.3s var(--ease) both;
}

.editing-bar {
  animation: mv-subir 0.3s var(--ease) both;
}

.editing-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  box-sizing: border-box;
  padding: 8px 64px 8px 8px;
  font-size: 13px;
  color: var(--text-2);
  background: var(--panel-2);
  border: 1px solid var(--border);
  border-radius: 10px;
}

.editing-bar button {
  flex-shrink: 0;
  background: transparent;
  color: var(--text-1b);
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  padding: 4px 10px;
  font-size: 13px;
  cursor: pointer;
}

.typing i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--muted);
  animation: blink 1.2s infinite ease-in-out;
}

.typing i:nth-child(2) { animation-delay: 0.15s; }
.typing i:nth-child(3) { animation-delay: 0.3s; }

@keyframes blink {
  0%, 80%, 100% { opacity: 0.25; }
  40% { opacity: 1; }
}

/* Botón de listado dentro del input (solo pantallas chicas) */
.tags-toggle {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  margin-left: -8px;
  padding: 0;
  background: transparent;
  color: var(--muted);
  border: 1px solid var(--border-strong);
  border-radius: 12px;
  cursor: pointer;
  transition: background var(--dur-1) var(--ease), color var(--dur-1) var(--ease), border-color var(--dur-1) var(--ease);
}

.tags-toggle:hover,
.tags-toggle.active {
  background: var(--hover);
  color: var(--text);
  border-color: var(--border-focus);
}

/* Aparición de los tags: se despliegan suavemente */
.tags-enter-active,
.tags-leave-active {
  transition: opacity var(--dur-2) var(--ease), transform var(--dur-2) var(--ease);
}

.tags-leave-active {
  transition-duration: var(--dur-1);
}

.tags-enter-from,
.tags-leave-to {
  opacity: 0;
  transform: translateY(6px);
}

/* Input + tags */
.composer {
  position: relative;
  width: 100%;
  max-width: 760px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

/* Flecha flotante para volver al final, centrada sobre los tags y el input */
.scroll-down {
  position: absolute;
  left: 50%;
  bottom: calc(100% + 14px);
  z-index: 5;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  padding: 0;
  translate: -50% 0;
  background: var(--glass-bg);
  -webkit-backdrop-filter: var(--glass-blur);
  backdrop-filter: var(--glass-blur);
  color: var(--text);
  border: 1px solid var(--glass-border);
  border-radius: 50%;
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.22);
  cursor: pointer;
  transition: transform var(--dur-1) var(--ease);
}

.scroll-down:hover {
  transform: translateY(2px);
}

.scroll-down-enter-active {
  transition: opacity var(--dur-2) var(--ease), transform var(--dur-2) var(--ease);
}

.scroll-down-leave-active {
  transition: opacity var(--dur-1) var(--ease), transform var(--dur-1) var(--ease);
}

.scroll-down-enter-from,
.scroll-down-leave-to {
  opacity: 0;
  transform: translateY(8px) scale(0.9);
}

/* Con conversación: mismo ancho que las respuestas, y separado de ellas */
.screen.has-messages .composer {
  max-width: 960px;
  margin-top: 12px;
}

/* Sobre el input, los tags se alinean a la izquierda como el resto de la conversación */
.screen.has-messages :deep(.tags) {
  justify-content: flex-start;
  transition: padding-right var(--dur-2) var(--ease);
}

/* Al escribir, el botón "+" flota sobre el input a la derecha: los tags le dejan espacio */
.screen.has-messages .composer.typing :deep(.tags) {
  padding-right: 60px;
}

/* Portada: saludo, cifras, input y temas, con un poco más de aire entre ellos */
.screen:not(.has-messages) .composer {
  gap: 14px;
}

/* En pantallas bajas o en el celular la portada puede no caber: se desplaza ella, no la página */
.screen:not(.has-messages) {
  justify-content: flex-start;
  overflow-y: auto;
  padding-top: 24px;
  padding-bottom: 24px;
}

/* Si cabe, queda centrada; si no, parte desde arriba y se puede bajar */
.screen:not(.has-messages) .composer {
  margin-block: auto;
}

@media (max-width: 768px) {
  .menu-btn {
    display: flex;
  }

  /* Sin franja superior: el primer mensaje parte bajo el botón flotante y luego pasa por debajo */
  .messages-inner {
    padding-top: 68px;
  }

  .messages {
    --fade-top: 64px;
  }

  .intro-logo img {
    height: 64px;
  }

  .bubble {
    max-width: 88%;
  }

  /* Botón de listado al ras del borde izquierdo del input, con el tamaño de los otros botones */
  .tags-toggle {
    width: 36px;
    height: 36px;
    margin-left: 0;
    border-radius: 50%;
  }
}
</style>
