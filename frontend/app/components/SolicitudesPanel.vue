<script setup lang="ts">
import type { Solicitud } from '~/composables/useSolicitudes'

const {
  abierto, vista, mias, bandeja, tipos, resumen, borrador, cargando, enviando, error, aviso,
  cerrarPanel, ver, nueva, enviar, escribir, cerrarSolicitud
} = useSolicitudes()
const { confirm } = useConfirm()

const lista = computed(() => (vista.value === 'bandeja' ? bandeja.value : mias.value))
const abiertaN = ref<number | null>(null)
const respuestas = reactive<Record<number, string>>({})
const campo = ref<HTMLTextAreaElement>()

const ESTADOS: Record<string, string> = { abierta: 'Esperando respuesta', respondida: 'Respondida', cerrada: 'Cerrada' }

// Al abrir el formulario, el cursor queda en el texto
watch([abierto, vista], () => {
  if (abierto.value && vista.value === 'nueva') nextTick(() => campo.value?.focus())
})

// Al cargar una lista, se despliega la primera que tenga algo nuevo
watch(lista, (items) => {
  if (abiertaN.value && items.some(s => s.n === abiertaN.value)) return
  const nuevaItem = items.find(s => (vista.value === 'bandeja' ? s.estado === 'abierta' : s.nueva_para_usuario))
  abiertaN.value = nuevaItem?.n ?? items[0]?.n ?? null
})

function fecha(texto: string) {
  // "2026-11-20 10:31:05" → "20-11-2026 10:31"
  const [d, h] = texto.split(' ')
  const [y, m, dia] = (d ?? '').split('-')
  return `${dia}-${m}-${y} ${(h ?? '').slice(0, 5)}`
}

function estadoDe(s: Solicitud) {
  if (vista.value === 'bandeja' && s.estado === 'abierta') return 'Por atender'
  return ESTADOS[s.estado] ?? s.estado
}

async function responder(s: Solicitud, cerrar = false) {
  const texto = (respuestas[s.n] ?? '').trim()
  if (!texto) return
  if (await escribir(s.n, texto, cerrar)) respuestas[s.n] = ''
}

async function terminar(s: Solicitud) {
  const ok = await confirm({
    title: '¿Cerrar esta solicitud?',
    message: 'Queda guardada con sus mensajes, pero ya no espera respuesta.',
    confirmText: 'Cerrar solicitud'
  })
  if (ok) cerrarSolicitud(s.n)
}

function onKey(e: KeyboardEvent) {
  if (abierto.value && e.key === 'Escape') cerrarPanel()
}
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <Transition name="panel">
    <div v-if="abierto" class="overlay" @click.self="cerrarPanel">
      <section class="panel" role="dialog" aria-modal="true" aria-label="Solicitudes">
        <header class="head">
          <h2>Solicitudes a Tuniche</h2>
          <button type="button" class="icon" title="Cerrar" aria-label="Cerrar" @click="cerrarPanel">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </header>

        <nav class="tabs">
          <button type="button" :class="{ active: vista === 'mias' }" @click="ver('mias')">
            Mis solicitudes
            <span v-if="resumen.sin_leer" class="badge">{{ resumen.sin_leer }}</span>
          </button>
          <button v-if="resumen.responsable" type="button" :class="{ active: vista === 'bandeja' }" @click="ver('bandeja')">
            Bandeja
            <span v-if="resumen.por_atender" class="badge">{{ resumen.por_atender }}</span>
          </button>
          <button type="button" class="nueva" :class="{ active: vista === 'nueva' }" @click="nueva()">
            + Nueva
          </button>
        </nav>

        <p v-if="aviso" class="aviso">{{ aviso }}</p>
        <p v-if="error" class="error">{{ error }}</p>

        <!-- Formulario -->
        <form v-if="vista === 'nueva'" class="form" @submit.prevent="enviar">
          <p class="hint">
            Escribe lo que necesitas o lo que no te calza. Queda registrado, lo revisa el equipo de Tuniche
            y la respuesta te llega a esta misma sección.
          </p>
          <div v-if="borrador.referencia" class="ref">
            <span class="ref-label">Sobre la respuesta</span>
            <strong>{{ borrador.referencia.titulo }}</strong>
            <span v-if="borrador.referencia.pregunta">Pregunta: «{{ borrador.referencia.pregunta }}»</span>
            <span v-if="borrador.referencia.filtros?.length">{{ borrador.referencia.filtros.join(' · ') }}</span>
            <button type="button" class="link" @click="borrador.referencia = null">Quitar</button>
          </div>
          <label>
            <span>Tipo</span>
            <select v-model="borrador.tipo">
              <option v-for="(texto, clave) in tipos" :key="clave" :value="clave">{{ texto }}</option>
            </select>
          </label>
          <label>
            <span>Mensaje</span>
            <textarea ref="campo" v-model="borrador.texto" rows="6" maxlength="2000" placeholder="Por ejemplo: los kilos de Santina de noviembre no me calzan con mis guías de despacho." />
          </label>
          <p v-if="!resumen.hay_responsables" class="hint warn">
            Todavía no hay una persona asignada para responder: tu solicitud queda registrada igual.
          </p>
          <div class="actions">
            <button type="button" class="ghost" @click="ver('mias')">Cancelar</button>
            <button type="submit" :disabled="enviando || borrador.texto.trim().length < 5">
              {{ enviando ? 'Enviando…' : 'Enviar a Tuniche' }}
            </button>
          </div>
        </form>

        <!-- Listas: las del usuario o la bandeja de quien atiende -->
        <div v-else class="list">
          <p v-if="cargando && !lista.length" class="empty">Cargando…</p>
          <div v-else-if="!lista.length" class="empty">
            <p v-if="vista === 'bandeja'">No hay solicitudes.</p>
            <template v-else>
              <p>Todavía no has enviado solicitudes.</p>
              <p class="hint">
                Si un dato no te calza o necesitas algo que el chat no responde, déjalo aquí
                y una persona de Tuniche te contesta.
              </p>
              <button type="button" @click="nueva()">Nueva solicitud</button>
            </template>
          </div>

          <article
            v-for="s in lista"
            :key="s.n"
            class="card"
            :class="{ open: abiertaN === s.n, nueva: vista === 'bandeja' ? s.estado === 'abierta' : s.nueva_para_usuario }"
          >
            <button type="button" class="card-head" :aria-expanded="abiertaN === s.n" @click="abiertaN = abiertaN === s.n ? null : s.n">
              <span class="card-title">
                <span class="num">N° {{ s.n }}</span>
                {{ s.tipo_texto }}
                <span v-if="vista === 'bandeja'" class="quien">· {{ s.nombre || s.rut }}</span>
              </span>
              <span class="card-meta">
                <span class="estado" :class="s.estado">{{ estadoDe(s) }}</span>
                <span class="cuando">{{ fecha(s.actualizada) }}</span>
              </span>
              <span class="preview">{{ s.mensajes[0]?.texto }}</span>
            </button>

            <div v-if="abiertaN === s.n" class="thread">
              <div v-if="s.referencia" class="ref">
                <span class="ref-label">Sobre la respuesta</span>
                <strong v-if="s.referencia.titulo">{{ s.referencia.titulo }}</strong>
                <span v-if="s.referencia.pregunta">Pregunta: «{{ s.referencia.pregunta }}»</span>
                <span v-if="s.referencia.filtros?.length">{{ s.referencia.filtros.join(' · ') }}</span>
                <span v-if="s.referencia.resumen">{{ s.referencia.resumen }}</span>
              </div>
              <div v-for="(m, i) in s.mensajes" :key="i" class="mensaje" :class="m.lado">
                <span class="autor">{{ m.lado === 'tuniche' ? `Tuniche · ${m.nombre}` : m.nombre }} · {{ fecha(m.fecha) }}</span>
                <p>{{ m.texto }}</p>
              </div>

              <form v-if="s.estado !== 'cerrada'" class="reply" @submit.prevent="responder(s)">
                <textarea
                  v-model="respuestas[s.n]"
                  rows="3"
                  maxlength="2000"
                  :placeholder="vista === 'bandeja' ? 'Escribe la respuesta…' : 'Agrega un mensaje…'"
                />
                <div class="actions">
                  <button type="button" class="ghost" @click="terminar(s)">Cerrar solicitud</button>
                  <button v-if="vista === 'bandeja'" type="button" class="ghost" :disabled="enviando || !(respuestas[s.n] ?? '').trim()" @click="responder(s, true)">
                    Responder y cerrar
                  </button>
                  <button type="submit" :disabled="enviando || !(respuestas[s.n] ?? '').trim()">
                    {{ vista === 'bandeja' ? 'Responder' : 'Enviar' }}
                  </button>
                </div>
              </form>
            </div>
          </article>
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
  max-width: 520px;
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

.head h2 {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
  color: var(--text);
}

.tabs {
  display: flex;
  gap: 6px;
  padding: 0 18px 12px;
  border-bottom: 1px solid var(--border);
}

.tabs button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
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

.tabs .nueva {
  margin-left: auto;
}

.badge {
  min-width: 18px;
  padding: 0 5px;
  border-radius: 9px;
  background: var(--accent);
  color: var(--accent-text);
  font-size: 11px;
  font-weight: 700;
  line-height: 18px;
  text-align: center;
}

.aviso,
.error {
  margin: 12px 18px 0;
  padding: 9px 12px;
  border-radius: 9px;
  font-size: 13px;
}

.aviso {
  background: var(--chip-bg);
  color: var(--text);
}

.error {
  background: var(--danger-bg);
  color: var(--danger);
}

.form,
.list {
  flex: 1;
  overflow-y: auto;
  padding: 16px 18px 24px;
}

.form {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.hint {
  margin: 0;
  font-size: 13px;
  line-height: 1.45;
  color: var(--muted);
}

.hint.warn {
  color: var(--text-2);
}

label {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
  color: var(--text-2);
}

select,
textarea {
  width: 100%;
  box-sizing: border-box;
  background: var(--panel-2);
  color: var(--text);
  border: 1px solid var(--border-strong);
  border-radius: 10px;
  padding: 9px 11px;
  font: inherit;
  font-size: 14px;
}

textarea {
  resize: vertical;
  line-height: 1.45;
}

select:focus-visible,
textarea:focus-visible {
  outline: 2px solid var(--border-focus);
  outline-offset: 1px;
}

.ref {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-left: 3px solid var(--accent);
  border-radius: 9px;
  background: var(--panel-2);
  font-size: 13px;
  color: var(--text-2);
  overflow-wrap: anywhere;
}

.ref strong {
  color: var(--text);
}

.ref-label {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--muted);
}

.link {
  align-self: flex-start;
  background: transparent;
  color: var(--muted);
  border: none;
  padding: 2px 0;
  font-size: 12px;
  font-weight: 500;
  text-decoration: underline;
}

.actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}

button {
  background: var(--accent);
  color: var(--accent-text);
  border: 1px solid transparent;
  border-radius: 9px;
  padding: 8px 14px;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  transition: filter var(--dur-1) var(--ease), background var(--dur-1) var(--ease);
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

button:focus-visible {
  outline: 2px solid var(--border-focus);
  outline-offset: 2px;
}

.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 36px 12px;
  text-align: center;
  color: var(--text-2);
  font-size: 14px;
}

.empty p {
  margin: 0;
}

.card {
  margin-bottom: 10px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--panel-2);
  overflow: hidden;
}

.card.nueva {
  border-color: var(--accent);
}

.card-head {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 4px 10px;
  width: 100%;
  padding: 12px 14px;
  background: transparent;
  color: var(--text);
  border: none;
  border-radius: 0;
  text-align: left;
  font-weight: 500;
}

.card-head:hover {
  background: var(--hover);
  filter: none;
}

.card-title {
  font-size: 14px;
  font-weight: 600;
}

.num {
  color: var(--muted);
  font-weight: 500;
}

.quien {
  font-weight: 500;
  color: var(--text-2);
}

.card-meta {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
  grid-row: span 2;
  font-size: 11px;
  color: var(--muted);
  white-space: nowrap;
}

.estado {
  padding: 1px 8px;
  border-radius: 9px;
  background: var(--chip-bg);
  color: var(--text-2);
  font-weight: 600;
}

.estado.respondida,
.card.nueva .estado.abierta {
  background: var(--accent);
  color: var(--accent-text);
}

.preview {
  overflow: hidden;
  font-size: 13px;
  font-weight: 400;
  color: var(--muted);
  white-space: nowrap;
  text-overflow: ellipsis;
}

.card.open .preview {
  display: none;
}

.thread {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 4px 14px 14px;
}

.mensaje {
  max-width: 92%;
  padding: 9px 12px;
  border-radius: 12px;
  background: var(--chip-bg);
  color: var(--text);
}

.mensaje.usuario {
  align-self: flex-end;
}

.mensaje.tuniche {
  align-self: flex-start;
  border: 1px solid var(--accent);
  background: var(--panel);
}

.autor {
  display: block;
  margin-bottom: 3px;
  font-size: 11px;
  color: var(--muted);
}

.mensaje p {
  margin: 0;
  font-size: 14px;
  line-height: 1.45;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.reply {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 4px;
}

.reply textarea {
  background: var(--panel);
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

@media (max-width: 600px) {
  .panel {
    max-width: none;
    border-left: none;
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
