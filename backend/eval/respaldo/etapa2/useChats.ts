import { idbGet, idbSet } from '~/utils/idb'

export type Cell = string | number | null

export interface TableData {
  columns: string[]
  rows: Cell[][]
  total: number
  // Columnas numéricas que se muestran con separador de miles
  measures?: string[]
  // Si viene, la tabla se puede seguir paginando con "Cargar más"
  page?: { endpoint: string }
}

// Respuesta ordenada del backend (título, cifras, puntos, sugerencias)
export interface Answer {
  title: string
  lead?: string
  stats?: { label: string, value: string }[]
  details?: { label: string, value: string }[]
  points?: string[]
  filters?: string[]
  suggestions?: { label: string, question: string }[]
}

// Archivo adjunto (foto, imagen o documento). Se guarda en el navegador junto al chat.
export interface Attachment {
  id: string
  kind: 'image' | 'file'
  name: string
  size: number
  type: string
  // Contenido en base64: imágenes reducidas y documentos de hasta 5 MB (los más grandes solo el nombre)
  dataUrl?: string
}

export interface ChatMessage {
  id: string
  role: 'user' | 'bot'
  text?: string
  attachments?: Attachment[]
  answer?: Answer
  table?: TableData
  loading?: boolean
  error?: boolean
}

export interface DateRange {
  desde: string
  hasta: string
}

// Formulario de comparación (preset "Comparar")
export interface CompareDraft {
  a: string
  b: string
  // Desglose opcional: '', 'facility', 'productor', 'especie', 'variedad' o 'dia'
  por: string
}

export interface Chat {
  id: string
  title: string
  createdAt: number
  updatedAt: number
  messages: ChatMessage[]
  // Filtros de la última respuesta: la siguiente pregunta los hereda
  context: Record<string, unknown>
  // Lo que quedó escrito en el input
  draft: string
  // Formulario de fechas abierto (preset "Facilities por fechas")
  dateForm: DateRange | null
  compareForm?: CompareDraft | null
  // Adjuntos elegidos que aún no se envían
  attachments?: Attachment[]
}

interface ChatResponse {
  text?: string
  answer?: Answer
  table?: TableData
  context?: Record<string, unknown>
}

const STORAGE_KEY = 'chat-state-v1'
const PAGE_SIZE = 50

const chats = ref<Chat[]>([])
const activeId = ref<string | null>(null)
const sidebarOpen = ref(true)
const ready = ref(false)

function uid() {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
}

function createChat(): Chat {
  const now = Date.now()
  return { id: uid(), title: 'Nuevo chat', createdAt: now, updatedAt: now, messages: [], context: {}, draft: '', dateForm: null, compareForm: null }
}

// ---------- guardado ----------
//
// El historial es de cada usuario y vive en el servidor (GET/PUT/DELETE /api/chats), así se ve
// igual en el celular y en el PC. El navegador guarda además una copia por usuario para abrir
// la app sin conexión y para conservar lo que no se sube: adjuntos, borradores y el chat abierto.

interface LocalState {
  chats: Chat[]
  activeId: string | null
  sidebarOpen: boolean
  // Chats que ya están en el servidor: si uno de estos deja de venir, se borró desde otro equipo
  synced: string[]
}

let owner: string | null = null             // RUT del usuario cuyos chats están cargados
let apiBaseUrl = ''
let onUnauthorized: () => void = () => {}
const sent = new Map<string, string>()      // lo último subido de cada chat, para no reenviar sin cambios
let saveTimer: ReturnType<typeof setTimeout> | undefined
let watching = false

const localKey = (rut: string) => `${STORAGE_KEY}:${rut}`

function fixInterrupted(list: Chat[]) {
  // Respuestas que quedaron a medias al cerrar la página
  for (const chat of list) {
    for (const msg of chat.messages ?? []) {
      if (msg.loading) {
        msg.loading = false
        if (!msg.text && !msg.table && !msg.answer) {
          msg.text = 'La respuesta se interrumpió al cerrar la página.'
          msg.error = true
        }
      }
    }
  }
}

// Lo que se sube: el chat sin el contenido de los adjuntos ni lo que quedó a medio escribir
function forServer(chat: Chat) {
  const copy = JSON.parse(JSON.stringify(chat)) as Chat
  copy.draft = ''
  copy.dateForm = null
  copy.compareForm = null
  delete copy.attachments
  for (const msg of copy.messages) {
    msg.attachments?.forEach(a => delete a.dataUrl)
  }
  return copy
}

function serverFetch<T>(path: string, options: Record<string, unknown> = {}) {
  return $fetch<T>(path, {
    baseURL: apiBaseUrl,
    ...options,
    onResponseError({ response }) {
      if (response.status === 401) onUnauthorized()
    }
  })
}

async function save() {
  const rut = owner
  if (!rut || !ready.value) return
  const current = chats.value
  // Se sube cada chat con mensajes que cambió y no está esperando una respuesta
  for (const chat of current) {
    if (!chat.messages.length || chat.messages.some(m => m.loading)) continue
    const body = JSON.stringify(forServer(chat))
    if (sent.get(chat.id) === body) continue
    try {
      await serverFetch(`/api/chats/${chat.id}`, { method: 'PUT', body: JSON.parse(body) })
      sent.set(chat.id, body)
    } catch {
      // Sin conexión o chat demasiado grande: queda en la copia local y se reintenta en el próximo cambio
    }
    if (owner !== rut) return
  }
  // Los que se borraron aquí se borran también en el servidor
  for (const id of [...sent.keys()]) {
    if (current.some(c => c.id === id)) continue
    try {
      await serverFetch(`/api/chats/${id}`, { method: 'DELETE' })
      sent.delete(id)
    } catch {
      // Se reintenta en el próximo guardado
    }
    if (owner !== rut) return
  }
  try {
    const state: LocalState = JSON.parse(JSON.stringify({
      chats: current, activeId: activeId.value, sidebarOpen: sidebarOpen.value, synced: [...sent.keys()]
    }))
    await idbSet(localKey(rut), state)
  } catch {
    // Sin almacenamiento disponible (modo privado, etc.): la app sigue funcionando sin copia local
  }
}

function scheduleSave() {
  clearTimeout(saveTimer)
  saveTimer = setTimeout(save, 600)
}

// Sube lo pendiente ahora (antes de cerrar sesión)
async function flush() {
  clearTimeout(saveTimer)
  await save()
}

// Saca de la memoria los chats del usuario que salió
function reset() {
  clearTimeout(saveTimer)
  owner = null
  ready.value = false
  sent.clear()
  chats.value = []
  activeId.value = null
}

// startFresh: el usuario acaba de iniciar sesión (no es una recarga con la sesión ya abierta)
async function load(rut: string, startFresh = false) {
  if (ready.value && owner === rut) return
  reset()
  owner = rut

  let local: LocalState | undefined
  try {
    local = await idbGet<LocalState>(localKey(rut))
  } catch {
    // IndexedDB no disponible: se trabaja solo con el servidor
  }
  const localChats = local?.chats ?? []
  let list = localChats

  try {
    const { chats: remote } = await serverFetch<{ chats: Chat[] }>('/api/chats')
    const remoteIds = new Set(remote.map(c => c.id))
    const wasSynced = new Set(local?.synced ?? [])
    const byId = new Map(localChats.map(c => [c.id, c]))
    // Manda la versión más nueva de cada chat; la local conserva adjuntos y borradores
    list = remote.map((r) => {
      const mine = byId.get(r.id)
      const keepMine = mine && mine.updatedAt >= r.updatedAt
      // "sent" parte con lo que tiene el servidor: si la versión local es más nueva, se subirá sola
      sent.set(r.id, JSON.stringify(forServer(r)))
      return keepMine ? mine : { ...createChat(), ...r }
    })
    // Locales que el servidor no tiene: si nunca se subieron (se hicieron sin conexión) se conservan
    // y se suben; si ya estaban arriba, se borraron desde otro equipo y se descartan
    for (const c of localChats) {
      if (!remoteIds.has(c.id) && !wasSynced.has(c.id)) list.push(c)
    }
  } catch {
    // Sin conexión: se muestra la copia local; al volver la conexión se sincroniza al recargar
  }
  if (owner !== rut) return

  fixInterrupted(list)
  chats.value = list
  const wanted = local?.activeId
  activeId.value = list.some(c => c.id === wanted) ? wanted! : [...list].sort((a, b) => b.updatedAt - a.updatedAt)[0]?.id ?? null
  sidebarOpen.value = local?.sidebarOpen ?? true
  if (window.matchMedia('(max-width: 768px)').matches) sidebarOpen.value = false
  // Recién iniciada la sesión se parte en la pantalla principal (un chat vacío), no en el último chat.
  // Se reutiliza uno vacío si ya existe, para no acumularlos
  const empty = startFresh ? chats.value.find(c => !c.messages.length) : undefined
  if (empty) {
    activeId.value = empty.id
  } else if (startFresh || !chats.value.length) {
    const chat = createChat()
    chats.value.push(chat)
    activeId.value = chat.id
  }
  ready.value = true
  if (!watching) {
    watching = true
    watch([chats, activeId, sidebarOpen], scheduleSave, { deep: true })
  }
  scheduleSave()
}

export function useChats() {
  const { public: { apiBase } } = useRuntimeConfig()
  const { expire } = useAuth()
  apiBaseUrl = apiBase
  onUnauthorized = expire
  // Igual que $fetch, pero si el backend responde 401 (sesión vencida) vuelve al ingreso
  const api = $fetch.create({
    onResponseError({ response }) {
      if (response.status === 401) expire()
    }
  })

  const activeChat = computed(() => chats.value.find(c => c.id === activeId.value) ?? null)
  const sortedChats = computed(() => [...chats.value].sort((a, b) => b.updatedAt - a.updatedAt))

  function newChat() {
    // Si el chat actual está vacío, se reutiliza en vez de crear otro
    if (activeChat.value && !activeChat.value.messages.length) return
    const chat = createChat()
    chats.value.push(chat)
    activeId.value = chat.id
  }

  function selectChat(id: string) {
    activeId.value = id
  }

  // No toca updatedAt: renombrar no debe mover el chat en el historial
  function renameChat(id: string, title: string) {
    const chat = chats.value.find(c => c.id === id)
    const clean = title.trim().slice(0, 80)
    if (chat && clean) chat.title = clean
  }

  function deleteChat(id: string) {
    chats.value = chats.value.filter(c => c.id !== id)
    if (activeId.value === id) {
      activeId.value = sortedChats.value[0]?.id ?? null
      if (!activeId.value) newChat()
    }
  }

  function isBusy(chat: Chat | null) {
    return !!chat?.messages.some(m => m.loading)
  }

  function pushMessage(chat: Chat, msg: Omit<ChatMessage, 'id'>) {
    chat.messages.push({ id: uid(), ...msg })
    chat.updatedAt = Date.now()
    if (msg.role === 'user' && chat.title === 'Nuevo chat') {
      // Sin texto (solo adjuntos), el chat toma el nombre del primer archivo
      const base = msg.text || msg.attachments?.[0]?.name || 'Nuevo chat'
      chat.title = base.length > 40 ? `${base.slice(0, 40).trim()}…` : base
    }
    // Devuelve el objeto reactivo para poder completarlo cuando llegue la respuesta
    return chat.messages[chat.messages.length - 1]!
  }

  async function request(chat: Chat, question: string, call: () => Promise<ChatResponse>, attachments: Attachment[] = []) {
    pushMessage(chat, { role: 'user', text: question, ...(attachments.length ? { attachments } : {}) })
    if (attachments.length) {
      // El backend todavía no lee archivos: se avisa en vez de ignorarlos en silencio
      const n = attachments.length
      pushMessage(chat, {
        role: 'bot',
        answer: {
          title: n === 1 ? 'Archivo recibido' : `${n} archivos recibidos`,
          lead: `Guardé ${n === 1 ? 'tu archivo' : 'tus archivos'} en este chat. Por ahora no puedo leer el contenido de fotos ni documentos: respondo preguntas sobre la recepción de fruta.`
        }
      })
      if (!question) return
    }
    const reply = pushMessage(chat, { role: 'bot', loading: true })
    try {
      const res = await call()
      reply.text = res.text
      reply.answer = res.answer
      reply.table = res.table
      if (res.context) chat.context = res.context
    } catch (err: any) {
      reply.text = err?.data?.detail
        ? 'No pude consultar la base de datos. Intenta de nuevo en un momento.'
        : 'No pude conectar con el backend. Revisa que el contenedor esté corriendo.'
      reply.error = true
    } finally {
      reply.loading = false
      chat.updatedAt = Date.now()
    }
  }

  // Pregunta escrita o preset de texto. `fresh` ignora los filtros previos del chat.
  function ask(chat: Chat, question: string, fresh = false, attachments: Attachment[] = []) {
    return request(chat, question, () => api<ChatResponse>('/api/chat', {
      baseURL: apiBase,
      method: 'POST',
      body: { message: question, context: fresh ? {} : chat.context }
    }), attachments)
  }

  // Preset que llama directo a un endpoint (GET)
  function askEndpoint(chat: Chat, question: string, endpoint: string) {
    return request(chat, question, () => api<ChatResponse>(endpoint, {
      baseURL: apiBase,
      query: { limit: PAGE_SIZE, offset: 0 }
    }))
  }

  async function loadMore(chat: Chat, msg: ChatMessage) {
    const table = msg.table
    if (!table?.page || msg.loading) return
    msg.loading = true
    try {
      const res = await api<ChatResponse>(table.page.endpoint, {
        baseURL: apiBase,
        query: { limit: PAGE_SIZE, offset: table.rows.length }
      })
      table.rows.push(...(res.table?.rows ?? []))
      table.total = res.table?.total ?? table.total
      chat.updatedAt = Date.now()
    } finally {
      msg.loading = false
    }
  }

  async function fetchCatalogs() {
    return api<Record<string, string[]>>('/api/recepcion-fruta/catalogos', { baseURL: apiBase })
  }

  // Descarga en Excel la tabla de un mensaje.
  // scope 'all': en tablas paginadas pide al backend todos los registros.
  // scope 'shown': solo las filas que ya están cargadas en el chat.
  async function exportTable(msg: ChatMessage, scope: 'all' | 'shown' = 'all') {
    const table = msg.table
    if (!table) return
    const title = msg.answer?.title ?? 'Datos'
    const filters = msg.answer?.filters ?? []
    const partial = table.rows.length < table.total
    const blob = table.page && scope === 'all'
      ? await api<Blob>(`${table.page.endpoint}/export`, { baseURL: apiBase, responseType: 'blob' })
      : await api<Blob>('/api/export/xlsx', {
        baseURL: apiBase,
        method: 'POST',
        responseType: 'blob',
        body: {
          title,
          info: [
            ...(filters.length ? [`Filtros: ${filters.join(' · ')}`] : []),
            ...(partial
              ? [`Filas exportadas: ${table.rows.length.toLocaleString('es-CL')} de ${table.total.toLocaleString('es-CL')} (las mostradas en el chat)`]
              : []),
            `Exportado el ${new Date().toLocaleString('es-CL')}`
          ],
          columns: table.columns,
          rows: table.rows,
          measures: table.measures ?? []
        }
      })
    // Nombre del archivo: título sin acentos ni símbolos + fecha
    const slug = title.normalize('NFD').replace(/[̀-ͯ]/g, '')
      .replace(/[^a-zA-Z0-9]+/g, '-').replace(/^-|-$/g, '').toLowerCase()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${slug || 'datos'}-${new Date().toISOString().slice(0, 10)}.xlsx`
    a.click()
    URL.revokeObjectURL(url)
  }

  async function fetchDateRange() {
    return api<{ min: string, max: string }>('/api/recepcion-fruta/rango', { baseURL: apiBase })
  }

  return {
    chats: sortedChats,
    activeChat,
    activeId,
    sidebarOpen,
    ready,
    load,
    flush,
    reset,
    newChat,
    selectChat,
    renameChat,
    deleteChat,
    isBusy,
    ask,
    askEndpoint,
    loadMore,
    fetchDateRange,
    fetchCatalogs,
    exportTable,
    PAGE_SIZE
  }
}
