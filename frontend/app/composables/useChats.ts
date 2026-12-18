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
  // Se pidió un gráfico: cómo dibujar esta misma tabla (ver ResultChart.vue)
  chart?: ChartSpec
  // Ranking dentro de cada grupo ("los 10 lotes de cada productor"): primera columna = grupo
  anidada?: boolean
}

export interface ChartSpec {
  tipo: 'barras' | 'linea' | 'comparar' | 'multiples' | 'pares' | 'torta' | 'tortas'
  medida: string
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
  // Mientras llega la respuesta: en qué va ("Consultando los datos…")
  status?: string
  // La frase de arriba es la de plantilla y se reemplaza cuando empiece a llegar el texto del modelo
  leadProvisional?: boolean
  // Valoración del usuario: 1 le sirvió, -1 no le sirvió
  rating?: 1 | -1
  // El usuario detuvo la respuesta antes de que terminara
  stopped?: boolean
  // El identificador de la pregunta que originó esta respuesta: une la valoración con el registro de uso
  ref?: string
}

// La última pregunta de un chat y los filtros que había antes de hacerla: con eso se puede
// editarla o pedir la respuesta de nuevo
export interface LastTurn {
  question: string
  context: Record<string, unknown>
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
  lastTurn?: LastTurn | null
  // Se está corrigiendo la última pregunta: al enviar, reemplaza a la anterior
  editing?: boolean
}

// Eventos de /api/chat/stream
type StreamEvent =
  | { tipo: 'estado', paso: string }
  | { tipo: 'datos', respuesta: ChatResponse & { lead_provisional?: boolean } }
  | { tipo: 'texto', delta: string }
  | { tipo: 'parte', respuesta: ChatResponse }
  | { tipo: 'fin', respuesta: ChatResponse }
  | { tipo: 'error', detalle?: string }

const STATUS: Record<string, string> = {
  entendiendo: 'Entendiendo la pregunta…',
  consultando: 'Consultando los datos…',
  redactando: 'Redactando la respuesta…'
}

interface ChatResponse {
  text?: string
  answer?: Answer
  table?: TableData
  context?: Record<string, unknown>
  // El usuario pidió dejar una solicitud a Tuniche: la app abre el formulario con lo que ya escribió
  solicitud?: { texto?: string, tipo?: string }
  // Si el mensaje traía varias consultas: las respuestas anteriores a esta, en orden
  antes?: ChatResponse[]
}

// Cierra la respuesta que se estaba mostrando con `done` y abre la siguiente (mensajes con varias consultas)
type Advance = (done: ChatResponse) => ChatMessage

const STORAGE_KEY = 'chat-state-v1'
const PAGE_SIZE = 50

const chats = ref<Chat[]>([])
const activeId = ref<string | null>(null)
const sidebarOpen = ref(true)
const ready = ref(false)

// Cómo llegó una pregunta: escrita, desde un botón o sugerencia, un formulario, o corrigiendo la anterior
export type Origen = 'escrita' | 'sugerida' | 'formulario' | 'edicion' | 'regenerar'
interface ChatBody { message: string, context: Record<string, unknown>, chat: string, ref: string, origen: Origen }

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
        delete msg.status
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
  copy.editing = false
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

async function load(rut: string) {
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
  // Al abrir o recargar la app siempre se parte en la pantalla principal (un chat vacío), no en el último chat.
  // Se reutiliza uno vacío si ya existe, para no acumularlos
  const empty = chats.value.find(c => !c.messages.length)
  if (empty) {
    activeId.value = empty.id
  } else {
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

  // Vuelve a la pantalla principal: reutiliza un chat vacío si existe, para no acumularlos
  function goHome() {
    if (activeChat.value && !activeChat.value.messages.length) return
    const empty = chats.value.find(c => !c.messages.length)
    if (empty) activeId.value = empty.id
    else newChat()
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

  // Pide la respuesta por partes y la va mostrando en `reply`: primero el estado, después las cifras
  // y la tabla, y el texto a medida que se escribe. Devuelve la respuesta definitiva.
  async function streamChat(body: ChatBody, reply: ChatMessage, advance: Advance, signal: AbortSignal) {
    let received = 0
    try {
      const res = await fetch(`${apiBase}/api/chat/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Accept': 'text/event-stream' },
        credentials: 'include',
        body: JSON.stringify(body),
        signal
      })
      if (res.status === 401) expire()
      if (!res.ok || !res.body) throw Object.assign(new Error(`HTTP ${res.status}`), { status: res.status })

      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      let final: ChatResponse | null = null
      const handle = (event: StreamEvent) => {
        received++
        if (event.tipo === 'estado') {
          reply.status = STATUS[event.paso] ?? ''
        } else if (event.tipo === 'datos') {
          // Cifras, tabla y la frase de plantilla: la tarjeta ya se puede leer completa
          reply.answer = event.respuesta.answer
          reply.table = event.respuesta.table ?? undefined
          reply.leadProvisional = !!event.respuesta.lead_provisional
        } else if (event.tipo === 'texto') {
          // El texto va a la respuesta ordenada si ya llegaron sus cifras; si no, es un mensaje simple.
          // El primer trozo del modelo reemplaza la frase de plantilla, en el mismo lugar
          if (reply.answer) {
            if (reply.leadProvisional) {
              reply.answer.lead = ''
              reply.leadProvisional = false
            }
            reply.answer.lead = (reply.answer.lead ?? '') + event.delta
          } else reply.text = (reply.text ?? '') + event.delta
        } else if (event.tipo === 'parte') {
          // Terminó una de varias consultas del mismo mensaje: lo que siga va en una respuesta nueva
          reply = advance(event.respuesta)
        } else if (event.tipo === 'fin') {
          final = event.respuesta
        } else if (event.tipo === 'error') {
          throw Object.assign(new Error('backend'), { data: { detail: event.detalle ?? 'error' } })
        }
      }
      for (;;) {
        const { done, value } = await reader.read()
        buffer += decoder.decode(value ?? new Uint8Array(), { stream: !done })
        let cut: number
        while ((cut = buffer.indexOf('\n\n')) >= 0) {
          const data = buffer.slice(0, cut).split('\n').filter(l => l.startsWith('data:')).map(l => l.slice(5).trim()).join('')
          buffer = buffer.slice(cut + 2)
          if (data) handle(JSON.parse(data) as StreamEvent)
        }
        if (done) break
      }
      if (!final) throw new Error('La respuesta llegó incompleta')
      return final as ChatResponse
    } catch (err: any) {
      // Si la respuesta en vivo no alcanzó a partir (proxy o red que no la permite), se pide completa
      // (si el usuario la detuvo, no se vuelve a pedir)
      if (signal.aborted || received || err?.status === 401 || err?.data) throw err
      const res = await api<ChatResponse>('/api/chat', { baseURL: apiBase, method: 'POST', body, signal })
      for (const previous of res.antes ?? []) advance(previous)
      return res
    }
  }

  // Una consulta en curso por chat: con esto se puede detener
  const running = new Map<string, AbortController>()
  // El identificador de la pregunta en curso de cada chat, para avisar al servidor si se detiene
  const refs = new Map<string, string>()

  // Detiene la consulta en curso del chat. Lo que ya había llegado (cifras, tabla, parte del texto) se conserva
  function stop(chat: Chat | null) {
    if (chat) running.get(chat.id)?.abort()
  }

  async function request(chat: Chat, question: string, call: (reply: ChatMessage, advance: Advance, signal: AbortSignal) => Promise<ChatResponse>, attachments: Attachment[] = []) {
    pushMessage(chat, { role: 'user', text: question, ...(attachments.length ? { attachments } : {}) })
    if (attachments.length) {
      // El backend todavía no lee archivos: se avisa en vez de ignorarlos en silencio
      const n = attachments.length
      pushMessage(chat, {
        role: 'bot',
        answer: {
          title: n === 1 ? 'Archivo recibido' : `${n} archivos recibidos`,
          lead: `Guardé ${n === 1 ? 'tu archivo' : 'tus archivos'} en este chat. Por ahora no puedo leer el contenido de fotos ni documentos: respondo preguntas sobre los datos de la fruta.`
        }
      })
      if (!question) return
    }
    // La respuesta lleva el identificador de su pregunta (si vino de `ask`), para poder valorarla después
    const ref = refs.get(chat.id)
    const pending = (): Omit<ChatMessage, 'id'> => ({ role: 'bot', loading: true, ...(ref ? { ref } : {}) })
    let reply = pushMessage(chat, pending())
    const advance: Advance = (done) => {
      reply.text = done.text
      reply.answer = done.answer
      reply.table = done.table
      reply.loading = false
      delete reply.status
      reply = pushMessage(chat, pending())
      return reply
    }
    const controller = new AbortController()
    running.set(chat.id, controller)
    try {
      const res = await call(reply, advance, controller.signal)
      reply.text = res.text
      reply.answer = res.answer
      reply.table = res.table
      if (res.context) chat.context = res.context
      if (res.solicitud) useSolicitudes().nueva({ texto: res.solicitud.texto ?? '', tipo: res.solicitud.tipo })
    } catch (err: any) {
      if (controller.signal.aborted) {
        // Detenida por el usuario: no es un error. Queda lo que alcanzó a llegar; los filtros del chat no cambian
        reply.stopped = true
        // Se anota en el registro de uso: es una señal de que la respuesta no iba bien o demoraba
        if (ref) api('/api/chat/detenida', { baseURL: apiBase, method: 'POST', body: { ref } }).catch(() => {})
        if (!reply.answer && !reply.table && !reply.text) reply.text = 'Detuviste esta consulta.'
      } else {
        reply.answer = undefined
        reply.table = undefined
        reply.text = err?.data?.detail
          ? 'No pude consultar los datos en este momento. Intenta de nuevo en unos minutos.'
          : 'No pude conectar con el servidor. Revisa tu conexión e intenta de nuevo.'
        reply.error = true
      }
    } finally {
      if (running.get(chat.id) === controller) {
        running.delete(chat.id)
        refs.delete(chat.id)
      }
      reply.loading = false
      delete reply.status
      chat.updatedAt = Date.now()
    }
  }

  // Pregunta escrita o preset de texto. `fresh` ignora los filtros previos del chat.
  // `origen` dice cómo llegó la pregunta (queda en el registro de uso).
  function ask(chat: Chat, question: string, fresh = false, attachments: Attachment[] = [], origen: Origen = 'escrita') {
    const context = fresh ? {} : chat.context
    const ref = uid()
    refs.set(chat.id, ref)
    // Se guarda cómo estaba el chat antes de preguntar, para poder editar o regenerar
    chat.lastTurn = question ? { question, context: JSON.parse(JSON.stringify(context)) } : null
    chat.editing = false
    return request(chat, question, (reply, advance, signal) =>
      streamChat({ message: question, context, chat: chat.id, ref, origen }, reply, advance, signal), attachments)
  }

  // ¿Se puede editar o regenerar? Solo la última pregunta, y si su respuesta ya terminó
  function canRedo(chat: Chat | null) {
    const turn = chat?.lastTurn
    if (!chat || !turn || isBusy(chat)) return false
    return lastQuestionIndex(chat) >= 0
  }

  function lastQuestionIndex(chat: Chat) {
    const q = chat.lastTurn?.question
    for (let i = chat.messages.length - 1; i >= 0; i--) {
      const m = chat.messages[i]!
      if (m.role === 'user') return m.text === q ? i : -1
    }
    return -1
  }

  // Quita la última pregunta con su respuesta y deja el chat como estaba antes de hacerla
  function rewind(chat: Chat) {
    const turn = chat.lastTurn
    const i = lastQuestionIndex(chat)
    if (!turn || i < 0) return null
    chat.messages.splice(i)
    chat.context = turn.context
    return turn
  }

  // Vuelve a pedir la respuesta de la última pregunta
  function regenerate(chat: Chat) {
    if (!canRedo(chat)) return
    const turn = rewind(chat)
    if (!turn) return
    chat.context = turn.context
    return ask(chat, turn.question, false, [], 'regenerar')
  }

  // Envía la corrección de la última pregunta, que reemplaza a la anterior
  function resend(chat: Chat, question: string) {
    if (canRedo(chat)) rewind(chat)
    chat.editing = false
    return ask(chat, question, false, [], 'edicion')
  }

  // Preset que llama directo a un endpoint (GET)
  function askEndpoint(chat: Chat, question: string, endpoint: string) {
    chat.lastTurn = null
    chat.editing = false
    return request(chat, question, (_reply, _advance, signal) => api<ChatResponse>(endpoint, {
      baseURL: apiBase,
      query: { limit: PAGE_SIZE, offset: 0 },
      signal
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

  // Descarga la tabla de un mensaje en Excel, o la respuesta completa (texto, cifras y tabla) en PDF.
  // scope 'all': en tablas paginadas pide al backend todos los registros (solo Excel).
  // scope 'shown': solo las filas que ya están cargadas en el chat.
  async function exportTable(msg: ChatMessage, scope: 'all' | 'shown' = 'all', format: 'xlsx' | 'pdf' = 'xlsx') {
    const table = msg.table
    if (!table) return
    const title = msg.answer?.title ?? 'Datos'
    const filters = msg.answer?.filters ?? []
    // La tabla completa de la última respuesta vive en el contexto del chat: si es la de este mensaje,
    // se exporta entera (hasta 500 filas) y no solo lo que se ve
    const guardada = activeChat.value?.context?._tabla as { titulo?: string, columns?: string[], rows?: unknown[], total?: number } | undefined
    const esUltima = [...(activeChat.value?.messages ?? [])].reverse().find(m => m.table)?.id === msg.id
    const completa = esUltima && !table.page && guardada?.titulo === title && Array.isArray(guardada?.rows) ? guardada : undefined
    const partial = completa ? (completa.total ?? 0) > (completa.rows?.length ?? 0) : table.rows.length < table.total
    const blob = table.page && scope === 'all' && format === 'xlsx'
      ? await api<Blob>(`${table.page.endpoint}/export`, { baseURL: apiBase, responseType: 'blob' })
      : await api<Blob>(`/api/export/${format}`, {
        baseURL: apiBase,
        method: 'POST',
        responseType: 'blob',
        body: {
          title,
          info: [
            ...(filters.length ? [`Filtros: ${filters.join(' · ')}`] : []),
            ...(partial
              ? [completa
                  ? `Filas exportadas: las primeras ${(completa.rows?.length ?? 0).toLocaleString('es-CL')} de ${(completa.total ?? 0).toLocaleString('es-CL')}`
                  : `Filas exportadas: ${table.rows.length.toLocaleString('es-CL')} de ${table.total.toLocaleString('es-CL')} (las mostradas en el chat)`]
              : []),
            `Exportado el ${new Date().toLocaleString('es-CL')}`
          ],
          columns: table.columns,
          rows: table.rows,
          measures: table.measures ?? [],
          // La pregunta de esta respuesta: en el registro, la descarga queda unida a ella
          ref: msg.ref ?? '',
          ...(completa ? { tabla: completa } : {}),
          // El PDF lleva además lo que acompaña a la tabla en el chat
          ...(format === 'pdf'
            ? {
                lead: msg.answer?.lead ?? msg.text ?? '',
                stats: msg.answer?.stats ?? [],
                details: msg.answer?.details ?? [],
                points: msg.answer?.points ?? []
              }
            : {})
        }
      })
    // Nombre del archivo: título sin acentos ni símbolos + fecha
    const slug = title.normalize('NFD').replace(/[̀-ͯ]/g, '')
      .replace(/[^a-zA-Z0-9]+/g, '-').replace(/^-|-$/g, '').toLowerCase()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${slug || 'datos'}-${new Date().toISOString().slice(0, 10)}.${format}`
    a.click()
    URL.revokeObjectURL(url)
  }

  // «Me sirvió» / «no me sirvió»: marcar de nuevo lo mismo quita la valoración
  async function rate(chat: Chat, msg: ChatMessage, valor: 1 | -1) {
    const anterior = msg.rating
    const nuevo = anterior === valor ? undefined : valor
    msg.rating = nuevo
    const i = chat.messages.findIndex(m => m.id === msg.id)
    const pregunta = chat.messages.slice(0, i).reverse().find(m => m.role === 'user')?.text ?? ''
    try {
      await api('/api/valoraciones', {
        baseURL: apiBase,
        method: 'POST',
        body: { mensaje: msg.id, valor: nuevo ?? 0, pregunta, titulo: msg.answer?.title ?? '', texto: msg.answer?.lead ?? msg.text ?? '', ref: msg.ref ?? '' }
      })
    } catch {
      msg.rating = anterior
    }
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
    goHome,
    selectChat,
    renameChat,
    deleteChat,
    isBusy,
    stop,
    ask,
    canRedo,
    regenerate,
    resend,
    askEndpoint,
    loadMore,
    fetchDateRange,
    fetchCatalogs,
    exportTable,
    rate,
    PAGE_SIZE
  }
}
