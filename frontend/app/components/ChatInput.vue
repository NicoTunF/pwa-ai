<script setup lang="ts">
import type { Attachment } from '~/composables/useChats'

const draft = defineModel<string>({ required: true })
// Adjuntos elegidos que se enviarán con el próximo mensaje
const files = defineModel<Attachment[]>('attachments', { default: () => [] })

const props = defineProps<{
  disabled?: boolean
  placeholder?: string
  // El chat todavía no lee fotos ni documentos: el botón "+" solo se muestra si se pide
  attachable?: boolean
  // Hay una consulta en curso: en vez de enviar, el botón la detiene
  running?: boolean
}>()

const emit = defineEmits<{
  submit: []
  stop: []
}>()

const root = ref<HTMLFormElement>()
const area = ref<HTMLTextAreaElement>()
const hasText = computed(() => !!draft.value.trim())
// Hay algo para enviar: texto o al menos un adjunto
const hasContent = computed(() => hasText.value || files.value.length > 0)
const canSend = computed(() => hasContent.value && !props.disabled)

// ---------- adjuntos ----------

const menuOpen = ref(false)
const attachOptions = [
  { key: 'camera', label: 'Tomar una foto' },
  { key: 'image', label: 'Subir una imagen' },
  { key: 'file', label: 'Subir un documento' }
] as const

const MAX_FILES = 4
const MAX_IMAGE_MB = 15
const MAX_DOC_MB = 10
const KEEP_DOC_MB = 5 // documentos más grandes se guardan sin contenido (solo nombre y tamaño)
const DOC_ACCEPT = '.pdf,.doc,.docx,.xls,.xlsx,.csv,.txt,.ppt,.pptx'

const cameraInput = ref<HTMLInputElement>()
const imageInput = ref<HTMLInputElement>()
const docInput = ref<HTMLInputElement>()

function pick(key: typeof attachOptions[number]['key']) {
  menuOpen.value = false
  const input = key === 'camera' ? cameraInput.value : key === 'image' ? imageInput.value : docInput.value
  input?.click()
}

function fileId() {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
}

function readAsDataUrl(file: Blob) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result as string)
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(file)
  })
}

// Las fotos se reducen (máx. 1600 px, JPEG) para que el historial no pese demasiado
async function shrinkImage(file: File) {
  const bitmap = await createImageBitmap(file)
  const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height))
  const canvas = document.createElement('canvas')
  canvas.width = Math.round(bitmap.width * scale)
  canvas.height = Math.round(bitmap.height * scale)
  canvas.getContext('2d')!.drawImage(bitmap, 0, 0, canvas.width, canvas.height)
  bitmap.close()
  return canvas.toDataURL('image/jpeg', 0.85)
}

async function onFiles(e: Event, kind: 'image' | 'file') {
  const input = e.target as HTMLInputElement
  const chosen = [...(input.files ?? [])]
  input.value = '' // permite elegir el mismo archivo otra vez
  const room = MAX_FILES - files.value.length
  if (chosen.length > room) showVoiceMsg(`Puedes adjuntar hasta ${MAX_FILES} archivos por mensaje.`)
  const added: Attachment[] = []
  for (const file of chosen.slice(0, Math.max(room, 0))) {
    const isImage = kind === 'image' || file.type.startsWith('image/')
    const limit = isImage ? MAX_IMAGE_MB : MAX_DOC_MB
    if (file.size > limit * 1024 * 1024) {
      showVoiceMsg(`"${file.name}" pesa más de ${limit} MB.`)
      continue
    }
    try {
      const dataUrl = isImage
        ? await shrinkImage(file)
        : file.size <= KEEP_DOC_MB * 1024 * 1024 ? await readAsDataUrl(file) : undefined
      added.push({
        id: fileId(),
        kind: isImage ? 'image' : 'file',
        name: file.name || (isImage ? 'foto.jpg' : 'documento'),
        size: file.size,
        type: isImage ? 'image/jpeg' : file.type,
        dataUrl
      })
    } catch {
      showVoiceMsg(`No se pudo leer "${file.name}".`)
    }
  }
  if (added.length) files.value = [...files.value, ...added]
  area.value?.focus()
}

function removeFile(id: string) {
  files.value = files.value.filter(f => f.id !== id)
}

function formatSize(bytes: number) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / 1024 / 1024).toFixed(1).replace('.', ',')} MB`
}

// El cuadro crece con el texto hasta un máximo, luego hace scroll
function resize() {
  const el = area.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = `${Math.min(el.scrollHeight, 180)}px`
  // La barra de desplazamiento solo aparece cuando el texto ya no cabe
  el.style.overflowY = el.scrollHeight > 180 ? 'auto' : 'hidden'
}

watch(draft, () => {
  nextTick(resize)
  // Al escribir, desaparece el aviso de "No te escuché"
  if (draft.value.trim()) missed.value = false
})
onMounted(resize)

// Enter envía; Shift+Enter hace salto de línea
function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    if (listening.value) recognition?.stop()
    if (canSend.value) emit('submit')
  }
}

// El menú se cierra con Esc o al hacer clic fuera
function onDocClick(e: MouseEvent) {
  if (menuOpen.value && !root.value?.contains(e.target as Node)) menuOpen.value = false
}
function onDocKey(e: KeyboardEvent) {
  if (menuOpen.value && e.key === 'Escape') menuOpen.value = false
}
onMounted(() => {
  document.addEventListener('click', onDocClick)
  document.addEventListener('keydown', onDocKey)
})
onBeforeUnmount(() => {
  document.removeEventListener('click', onDocClick)
  document.removeEventListener('keydown', onDocKey)
})

// ---------- dictado por voz (reconocimiento de voz del navegador) ----------

const listening = ref(false)
// El dictado terminó sin captar nada: el input muestra "No te escuché…" unos segundos
const missed = ref(false)
let missedTimer: ReturnType<typeof setTimeout> | undefined
const speaking = ref(false)
let speakingTimer: ReturnType<typeof setTimeout> | undefined
const voiceMsg = ref<string | null>(null)
let recognition: any = null
let msgTimer: ReturnType<typeof setTimeout> | undefined

function showVoiceMsg(text: string, ms = 5000) {
  voiceMsg.value = text
  clearTimeout(msgTimer)
  if (ms) msgTimer = setTimeout(() => (voiceMsg.value = null), ms)
}

const VOICE_ERRORS: Record<string, string> = {
  'not-allowed': 'Permite el uso del micrófono en el navegador para dictar.',
  'service-not-allowed': 'Este navegador no permite el dictado por voz. Prueba con Chrome.',
  'network': 'El dictado no está disponible en este navegador (Brave lo bloquea). Prueba con Chrome.',
  'no-speech': 'No te escuché. Toca el micrófono y vuelve a intentarlo.',
  'audio-capture': 'No se encontró un micrófono.'
}

function toggleVoice() {
  if (listening.value) {
    recognition?.stop()
    return
  }
  const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition
  if (!window.isSecureContext) {
    return showVoiceMsg('El micrófono solo funciona con HTTPS (o en este mismo PC con localhost).')
  }
  if (!SR) return showVoiceMsg('Este navegador no permite dictar por voz. Prueba con Chrome o Edge.')

  menuOpen.value = false
  // Lo dictado se agrega a lo que ya estaba escrito
  const base = draft.value.trim() ? `${draft.value.trim()} ` : ''
  recognition = new SR()
  recognition.lang = 'es-CL'
  // Resultados parciales: cada palabra entra a la caja apenas se reconoce, no recién al terminar
  recognition.interimResults = true
  // En escritorio la escucha queda abierta (modo continuo) y se corta sola tras un silencio; así el texto
  // va llegando de a poco. En celulares el modo continuo repite frases (Android), así que allí sigue el
  // modo de una frase, que también entrega parciales.
  const movil = /Android|iPhone|iPad|iPod/i.test(navigator.userAgent)
  recognition.continuous = !movil
  // Si termina sin haber captado nada, se avisa dentro del input
  let heard = false
  let failed = false
  // Silencio: con algo ya dictado, 1,5 s sin palabras nuevas termina el dictado; sin nada, a los 8 s
  let silencio: ReturnType<typeof setTimeout> | undefined
  const esperarSilencio = (ms: number) => {
    clearTimeout(silencio)
    if (recognition?.continuous) silencio = setTimeout(() => recognition?.stop(), ms)
  }
  recognition.onstart = () => {
    listening.value = true
    voiceMsg.value = null
    missed.value = false
    esperarSilencio(8000)
  }
  recognition.onresult = (e: any) => {
    // Lo ya confirmado más lo que se está oyendo en este momento (parcial)
    let text = ''
    for (let i = 0; i < e.results.length; i++) text += e.results[i][0].transcript
    text = text.replace(/\s+/g, ' ').trimStart()
    if (text.trim()) heard = true
    draft.value = base + text
    esperarSilencio(heard ? 1500 : 8000)
    // Mientras llegan palabras, las olas se agitan un poco más
    speaking.value = true
    clearTimeout(speakingTimer)
    speakingTimer = setTimeout(() => (speaking.value = false), 600)
  }
  recognition.onerror = (e: any) => {
    // "no-speech" no es un fallo del micrófono: se trata igual que no haber captado nada
    if (e.error === 'aborted' || e.error === 'no-speech') return
    failed = true
    showVoiceMsg(VOICE_ERRORS[e.error] ?? 'No se pudo usar el micrófono.')
  }
  recognition.onend = () => {
    clearTimeout(silencio)
    listening.value = false
    if (!heard && !failed) {
      // Con el input vacío el aviso va en su lugar; si ya había texto, en el aviso flotante
      if (draft.value.trim()) {
        showVoiceMsg('No te escuché, inténtalo de nuevo', 4000)
      } else {
        missed.value = true
        clearTimeout(missedTimer)
        missedTimer = setTimeout(() => (missed.value = false), 4000)
      }
    }
    // Lo dictado se envía solo, como en una conversación por voz
    // (se espera un instante para que el último texto dictado ya esté registrado)
    if (heard && !failed) {
      nextTick(() => {
        if (canSend.value) emit('submit')
      })
      return
    }
    area.value?.focus()
  }
  recognition.start()
}

onBeforeUnmount(() => recognition?.abort())

defineExpose({ focus: () => area.value?.focus() })
</script>

<template>
  <form ref="root" class="chat-input" :class="{ 'has-text': hasContent, 'has-files': files.length, 'no-attach': !attachable, listening, missed }" @submit.prevent="canSend && emit('submit')" @click="area?.focus()">
    <!-- Botones opcionales a la izquierda del texto (p. ej. mostrar consultas en el celular) -->
    <!-- Adjuntos elegidos: miniaturas de fotos y fichas de documentos, con botón para quitar -->
    <TransitionGroup v-if="files.length" name="file" tag="div" class="files" @click.stop>
      <div v-for="f in files" :key="f.id" class="file" :class="'is-' + f.kind">
        <img v-if="f.kind === 'image' && f.dataUrl" :src="f.dataUrl" :alt="f.name">
        <template v-else>
          <span class="file-icon">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
              <path d="M14 3v5h5" />
            </svg>
          </span>
          <span class="file-meta">
            <span class="file-name">{{ f.name }}</span>
            <span class="file-size">{{ formatSize(f.size) }}</span>
          </span>
        </template>
        <button type="button" class="file-remove" :title="'Quitar ' + f.name" :aria-label="'Quitar ' + f.name" @click="removeFile(f.id)">
          <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round">
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
      </div>
    </TransitionGroup>

    <!-- Selectores de archivo ocultos (los abre el menú "+") -->
    <input ref="cameraInput" class="hidden-input" type="file" accept="image/*" capture="environment" @change="onFiles($event, 'image')">
    <input ref="imageInput" class="hidden-input" type="file" accept="image/*" multiple @change="onFiles($event, 'image')">
    <input ref="docInput" class="hidden-input" type="file" :accept="DOC_ACCEPT" multiple @change="onFiles($event, 'file')">

    <slot name="start" />
    <!-- Mientras escucha: olas de fondo en todo el input (detrás del texto); crecen cuando hablas -->
    <Transition name="ocean">
      <span v-if="listening" class="ocean" :class="{ speaking }" aria-hidden="true">
        <svg v-for="n in 3" :key="n" class="wave" :class="'w' + n" viewBox="0 0 240 28" preserveAspectRatio="none">
          <path d="M0 14 Q 5 7 10 14 T 20 14 T 30 14 T 40 14 T 50 14 T 60 14 T 70 14 T 80 14 T 90 14 T 100 14 T 110 14 T 120 14 T 130 14 T 140 14 T 150 14 T 160 14 T 170 14 T 180 14 T 190 14 T 200 14 T 210 14 T 220 14 T 230 14 T 240 14 V 28 H 0 Z" />
        </svg>
      </span>
    </Transition>
    <textarea
      ref="area"
      v-model="draft"
      rows="1"
      :placeholder="listening ? 'Escuchando… habla ahora' : missed ? 'No te escuché, inténtalo de nuevo' : (placeholder ?? 'Escribe un mensaje...')"
      autocomplete="off"
      @keydown="onKeydown"
    />

    <!-- Con una consulta en curso: botón para detenerla. Si no, con texto: botón de enviar -->
    <Transition name="send">
      <button
        v-if="running"
        key="stop"
        type="button"
        class="send-btn stop-btn"
        title="Detener la consulta"
        aria-label="Detener la consulta"
        @click.stop="emit('stop')"
      >
        <svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true">
          <rect x="5" y="5" width="14" height="14" rx="2.5" />
        </svg>
      </button>
      <button
        v-else-if="hasContent"
        key="send"
        type="submit"
        class="send-btn"
        :disabled="!canSend"
        title="Enviar (Enter)"
        aria-label="Enviar"
        @click.stop
      >
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 19V5M5 12l7-7 7 7" />
        </svg>
      </button>
    </Transition>

    <!-- "+" de adjuntos: dentro del input cuando está vacío; al escribir sube a flotar en la esquina -->
    <div v-if="attachable" class="attach" :class="{ floating: hasText }" @click.stop>
      <button
        type="button"
        class="attach-btn"
        :class="{ open: menuOpen }"
        title="Adjuntar"
        aria-label="Adjuntar"
        :aria-expanded="menuOpen"
        @click="menuOpen = !menuOpen"
      >
        <svg class="plus" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
          <path d="M12 5v14M5 12h14" />
        </svg>
      </button>

      <Transition name="menu">
        <div v-if="menuOpen" class="menu" role="menu">
          <p class="menu-title">Adjuntar</p>
          <button
            v-for="opt in attachOptions"
            :key="opt.key"
            type="button"
            class="menu-item"
            role="menuitem"
            @click="pick(opt.key)"
          >
            <svg v-if="opt.key === 'camera'" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M4 8h3l2-3h6l2 3h3a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z" />
              <circle cx="12" cy="13.5" r="3.5" />
            </svg>
            <svg v-else-if="opt.key === 'image'" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <rect x="3" y="4" width="18" height="16" rx="2" />
              <circle cx="9" cy="10" r="1.8" />
              <path d="M21 16l-5-5-9 9" />
            </svg>
            <svg v-else viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
              <path d="M14 3v5h5M9 13h6M9 17h6" />
            </svg>
            <span class="menu-label">{{ opt.label }}</span>
          </button>
        </div>
      </Transition>
    </div>

    <!-- Micrófono: dicta la pregunta y la escribe en el input -->
    <button
      type="button"
      class="mic-btn"
      :class="{ active: listening }"
      :title="listening ? 'Detener dictado' : 'Dictar por voz'"
      :aria-label="listening ? 'Detener dictado' : 'Dictar por voz'"
      :aria-pressed="listening"
      @click.stop="toggleVoice"
    >
      <svg v-if="!listening" viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
        <rect x="9" y="3" width="6" height="11" rx="3" />
        <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
      </svg>
      <svg v-else viewBox="0 0 24 24" width="16" height="16" fill="currentColor">
        <rect x="6" y="6" width="12" height="12" rx="2.5" />
      </svg>
    </button>

    <!-- Aviso del dictado (escuchando, permisos, navegador sin soporte) -->
    <Transition name="voice">
      <div v-if="voiceMsg" class="voice-msg" role="status">
        {{ voiceMsg }}
      </div>
    </Transition>
  </form>
</template>

<style scoped>
.chat-input {
  display: flex;
  align-items: flex-end;
  gap: 10px;
  width: 100%;
  box-sizing: border-box;
  padding: 10px 10px 10px 18px;
  background: var(--field);
  border: 1px solid var(--border-strong);
  border-radius: 22px;
  box-shadow: 0 0 0 1px var(--glow-1), 0 10px 30px var(--glow-2);
  cursor: text;
  transition: border-color var(--dur-1) var(--ease), box-shadow var(--dur-1) var(--ease);
}

.chat-input:focus-within {
  border-color: var(--border-focus);
  box-shadow: 0 0 0 4px var(--glow-3), 0 10px 36px var(--glow-4);
}

textarea {
  flex: 1;
  min-width: 0;
  /* La altura calculada incluye el padding: así una línea mide lo mismo que el botón */
  box-sizing: border-box;
  max-height: 180px;
  margin: 0;
  padding: 8px 0;
  background: transparent;
  border: none;
  outline: none;
  resize: none;
  color: var(--text);
  font: inherit;
  font-size: 16px;
  line-height: 1.45;
}

textarea::placeholder {
  color: var(--muted);
}

/* ---------- enviar ---------- */

.send-btn {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  padding: 0;
  background: var(--accent);
  color: var(--accent-text);
  border: none;
  border-radius: 50%;
  box-shadow: 0 6px 16px rgba(0, 0, 0, 0.22);
  cursor: pointer;
  transition: transform var(--dur-1) var(--ease), opacity var(--dur-1) var(--ease);
}

.send-btn:hover:not(:disabled) {
  transform: translateY(-1px);
}

.send-btn:active:not(:disabled) {
  transform: scale(0.94);
}

.send-btn:disabled {
  opacity: 0.35;
  cursor: default;
}

.send-btn:focus-visible,
.attach-btn:focus-visible {
  outline: 2px solid var(--border-focus);
  outline-offset: 2px;
}

/* El botón de enviar aparece creciendo y girando un poco */
.send-enter-active {
  transition: opacity var(--dur-2) var(--ease), transform var(--dur-2) var(--ease);
}

.send-leave-active {
  transition: opacity var(--dur-1) var(--ease), transform var(--dur-1) var(--ease);
}

.send-enter-from,
.send-leave-to {
  opacity: 0;
  transform: scale(0.4) rotate(-45deg);
}

/* ---------- adjuntar (+) ---------- */

/* Sin texto deja espacio a la derecha para el "+"; con texto lo ocupa el botón de enviar */
.chat-input {
  position: relative;
  padding-right: 10px;
  transition:
    border-color var(--dur-1) var(--ease),
    box-shadow var(--dur-1) var(--ease),
    padding-right var(--dur-2) var(--ease);
}

/* Sin texto, el "+" va a la izquierda del micrófono: el texto le deja ese espacio */
textarea {
  margin-right: 48px;
  transition: margin-right var(--dur-2) var(--ease);
}

.chat-input.has-text textarea,
.chat-input.no-attach textarea {
  margin-right: 0;
}

.attach {
  position: absolute;
  right: 58px;
  bottom: 10px;
  z-index: 2;
  cursor: default;
  transition: bottom var(--dur-2) var(--ease), right var(--dur-2) var(--ease);
}

/* Con texto: sale del input y flota encima, alineado con su borde derecho */
.attach.floating {
  bottom: calc(100% + 10px);
  right: 2px;
}

.attach-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  padding: 0;
  background: var(--field);
  color: var(--text-2);
  border: 1px solid var(--border-strong);
  border-radius: 50%;
  cursor: pointer;
  transition:
    width var(--dur-2) var(--ease),
    height var(--dur-2) var(--ease),
    background var(--dur-1) var(--ease),
    color var(--dur-1) var(--ease),
    border-color var(--dur-1) var(--ease),
    box-shadow var(--dur-2) var(--ease),
    transform var(--dur-1) var(--ease);
}

.attach.floating .attach-btn {
  width: 44px;
  height: 44px;
  /* Vidrio difuminado: deja ver el contenido que pasa por detrás */
  background: var(--glass-bg);
  -webkit-backdrop-filter: var(--glass-blur);
  backdrop-filter: var(--glass-blur);
  border-color: var(--glass-border);
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.22);
}

.attach-btn:hover,
.attach-btn.open {
  background: var(--hover);
  color: var(--text);
  border-color: var(--border-focus);
}

.attach-btn:active {
  transform: scale(0.92);
}

/* El "+" gira para convertirse en "×" mientras el menú está abierto */
.plus {
  transition: transform var(--dur-2) var(--ease), width var(--dur-2) var(--ease), height var(--dur-2) var(--ease);
}

.attach.floating .plus {
  width: 24px;
  height: 24px;
}

.attach-btn.open .plus {
  transform: rotate(45deg);
}

/* ---------- micrófono ---------- */

.mic-btn {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  padding: 0;
  background: transparent;
  color: var(--text-2);
  border: 1px solid var(--border-strong);
  border-radius: 50%;
  cursor: pointer;
  transition:
    background var(--dur-1) var(--ease),
    color var(--dur-1) var(--ease),
    border-color var(--dur-1) var(--ease),
    transform var(--dur-1) var(--ease);
}

.mic-btn:hover {
  background: var(--hover);
  color: var(--text);
  border-color: var(--border-focus);
}

.mic-btn:active {
  transform: scale(0.92);
}

.mic-btn:focus-visible {
  outline: 2px solid var(--border-focus);
  outline-offset: 2px;
}

/* Escuchando: azul océano con ondas que se expanden alrededor, como en el agua */
.mic-btn.active {
  background: linear-gradient(160deg, #4dd0e1 0%, #1e88e5 55%, #0d47a1 100%);
  color: #fff;
  border-color: transparent;
  animation: mic-ripple 2.6s ease-out infinite;
}

@keyframes mic-ripple {
  0% { box-shadow: 0 0 0 0 rgba(30, 136, 229, 0.45), 0 0 0 0 rgba(77, 208, 225, 0.35); }
  60% { box-shadow: 0 0 0 10px rgba(30, 136, 229, 0), 0 0 0 4px rgba(77, 208, 225, 0.2); }
  100% { box-shadow: 0 0 0 14px rgba(30, 136, 229, 0), 0 0 0 10px rgba(77, 208, 225, 0); }
}

.chat-input.listening {
  border-color: #1e88e5;
}

/* "Escuchando… habla ahora" en azul, junto a las olas */
.chat-input.listening textarea::placeholder {
  color: #1e88e5;
}

/* No captó nada: el aviso en el input en tono ámbar */
.chat-input.missed {
  border-color: #e0a030;
}

.chat-input.missed textarea::placeholder {
  color: #c98a1a;
}

/* Aviso flotante sobre el input, a la izquierda */
.voice-msg {
  position: absolute;
  left: 14px;
  bottom: calc(100% + 10px);
  z-index: 3;
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: calc(100% - 90px);
  padding: 7px 12px;
  font-size: 13px;
  color: var(--text-1);
  background: var(--glass-bg);
  -webkit-backdrop-filter: var(--glass-blur);
  backdrop-filter: var(--glass-blur);
  border: 1px solid var(--glass-border);
  border-radius: 12px;
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.18);
  cursor: default;
}

/* ---------- océano (mientras escucha) ---------- */

/* Capa de fondo que ocupa todo el input y se recorta con sus bordes redondeados */
.ocean {
  position: absolute;
  inset: 0;
  z-index: 0;
  overflow: hidden;
  border-radius: inherit;
  pointer-events: none;
}

/* El texto y los botones quedan por encima de las olas */
.chat-input > textarea,
.chat-input > .files,
.chat-input > .send-btn,
.chat-input > .mic-btn,
.chat-input > :slotted(*) {
  position: relative;
  z-index: 1;
}

/* Las olas ocupan la mitad inferior del input */
.ocean .wave {
  height: 55%;
}

/* Cada ola mide el doble del recuadro y se desliza media vuelta: así el movimiento no tiene cortes */
.wave {
  position: absolute;
  left: 0;
  bottom: 0;
  width: 200%;
  height: 100%;
  transform-origin: bottom;
  transition: transform 0.7s var(--ease);
}

.wave path {
  fill: currentColor;
}

.wave.w1 {
  color: rgba(13, 71, 161, 0.22);
  animation: wave-move 5.2s linear infinite;
  transform: scaleY(0.75);
}

.wave.w2 {
  color: rgba(30, 136, 229, 0.26);
  animation: wave-move 3.9s linear infinite reverse;
  transform: scaleY(0.6);
  bottom: -2px;
}

.wave.w3 {
  color: rgba(77, 208, 225, 0.34);
  animation: wave-move 2.9s linear infinite;
  transform: scaleY(0.45);
  bottom: -4px;
}

/* Las olas suben desde el fondo al empezar a escuchar */
.ocean-enter-active {
  transition: opacity var(--dur-2) var(--ease), transform var(--dur-2) var(--ease);
}

.ocean-leave-active {
  transition: opacity var(--dur-1) var(--ease), transform var(--dur-1) var(--ease);
}

.ocean-enter-from,
.ocean-leave-to {
  opacity: 0;
  transform: translateY(40%);
}

/* Hablando: las olas suben */
.ocean.speaking .wave.w1 { transform: scaleY(1); }
.ocean.speaking .wave.w2 { transform: scaleY(0.85); }
.ocean.speaking .wave.w3 { transform: scaleY(0.7); }

@keyframes wave-move {
  from { translate: 0 0; }
  to { translate: -50% 0; }
}

.voice-enter-active {
  transition: opacity var(--dur-2) var(--ease), transform var(--dur-2) var(--ease);
}

.voice-leave-active {
  transition: opacity var(--dur-1) var(--ease), transform var(--dur-1) var(--ease);
}

.voice-enter-from,
.voice-leave-to {
  opacity: 0;
  transform: translateY(6px);
}

@media (prefers-reduced-motion: reduce) {
  .mic-btn.active,
  .wave {
    animation: none;
  }
}

/* ---------- adjuntos elegidos ---------- */

/* Con adjuntos, la fila de miniaturas va arriba y el texto y los botones pasan abajo */
.chat-input.has-files {
  flex-wrap: wrap;
}

.files {
  flex-basis: 100%;
  display: flex;
  gap: 8px;
  overflow-x: auto;
  padding: 2px 2px 4px;
  scrollbar-width: none;
}

.file {
  position: relative;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  height: 56px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--panel-2);
  cursor: default;
}

.file.is-image {
  width: 56px;
  overflow: hidden;
}

.file.is-image img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.file.is-file {
  max-width: 220px;
  padding: 0 34px 0 10px;
}

.file-icon {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: 9px;
  background: var(--chip-bg);
  color: var(--text-2);
}

.file-meta {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.file-name {
  font-size: 13px;
  color: var(--text-1);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.file-size {
  font-size: 11px;
  color: var(--muted);
}

.file-remove {
  position: absolute;
  top: 4px;
  right: 4px;
  display: flex;
  padding: 4px;
  background: rgba(0, 0, 0, 0.6);
  color: #fff;
  border: none;
  border-radius: 50%;
  cursor: pointer;
}

.file-remove:hover {
  background: rgba(0, 0, 0, 0.8);
}

.file-enter-active,
.file-leave-active {
  transition: opacity var(--dur-1) var(--ease), transform var(--dur-1) var(--ease);
}

.file-enter-from,
.file-leave-to {
  opacity: 0;
  transform: scale(0.85);
}

.hidden-input {
  display: none;
}

/* ---------- menú de adjuntos ---------- */

.menu {
  position: absolute;
  right: 0;
  bottom: calc(100% + 12px);
  z-index: 20;
  /* Se ajusta al texto de las opciones (ya no lleva la etiqueta "Próximamente") */
  width: max-content;
  min-width: 200px;
  padding: 6px;
  background: var(--panel);
  border: 1px solid var(--border-2);
  border-radius: 14px;
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.3);
  transform-origin: bottom right;
}

.menu-title {
  margin: 4px 10px 6px;
  font-size: 12px;
  color: var(--muted-2);
  text-transform: uppercase;
  letter-spacing: 0.04em;
}

.menu-item {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 9px 10px;
  background: transparent;
  color: var(--text-2);
  border: none;
  border-radius: 10px;
  font: inherit;
  font-size: 14px;
  text-align: left;
}

.menu-item {
  cursor: pointer;
  transition: background var(--dur-1) var(--ease), color var(--dur-1) var(--ease);
}

.menu-item:hover,
.menu-item:focus-visible {
  background: var(--hover);
  color: var(--text);
  outline: none;
}

.menu-item:disabled {
  cursor: not-allowed;
}

.menu-item:disabled svg,
.menu-item:disabled .menu-label {
  opacity: 0.5;
}

.menu-label {
  flex: 1;
  white-space: nowrap;
}


/* El menú se despliega hacia arriba desde el botón */
.menu-enter-active {
  transition: opacity var(--dur-2) var(--ease), transform var(--dur-2) var(--ease);
}

.menu-leave-active {
  transition: opacity var(--dur-1) var(--ease), transform var(--dur-1) var(--ease);
}

.menu-enter-from,
.menu-leave-to {
  opacity: 0;
  transform: translateY(8px) scale(0.95);
}

@media (max-width: 768px) {
  /* Celular: menos relleno y botones algo más chicos para dejarle espacio al texto */
  .chat-input {
    gap: 8px;
    padding: 7px;
    border-radius: 20px;
  }

  .chat-input.has-text {
    padding-right: 7px;
  }

  .attach {
    right: 51px;
    bottom: 7px;
  }

  textarea {
    margin-right: 44px;
  }


  .attach-btn,
  .send-btn,
  .mic-btn {
    width: 36px;
    height: 36px;
  }

  .attach.floating .attach-btn {
    width: 42px;
    height: 42px;
  }

  .attach.floating {
    right: 0;
  }

  textarea {
    padding: 7px 0;
  }

  .menu {
    max-width: calc(100vw - 48px);
  }
}
</style>
