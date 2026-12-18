<script setup lang="ts">
import type { Chat } from '~/composables/useChats'

defineProps<{
  chats: Chat[]
  activeId: string | null
  open: boolean
  busyIds: string[]
  theme: 'dark' | 'light'
  canInstall?: boolean
  userName?: string
  // Respuestas sin leer (y solicitudes por atender, para quien las responde)
  requestsBadge?: number
  // Muestra la entrada al panel de administración
  isAdmin?: boolean
}>()

const emit = defineEmits<{
  toggle: []
  new: []
  home: []
  select: [id: string]
  delete: [id: string]
  rename: [id: string, title: string]
  theme: []
  install: []
  logout: []
  requests: []
  admin: []
}>()

// Versión de la app (frontend/package.json), bajo el logo
const { public: { version } } = useRuntimeConfig()

// Edición del título de un chat
const editingId = ref<string | null>(null)
const editTitle = ref('')
const editInput = ref<HTMLInputElement[]>()

function startRename(chat: Chat) {
  editingId.value = chat.id
  editTitle.value = chat.title
  nextTick(() => {
    editInput.value?.[0]?.focus()
    editInput.value?.[0]?.select()
  })
}

function saveRename() {
  if (editingId.value && editTitle.value.trim()) emit('rename', editingId.value, editTitle.value)
  editingId.value = null
}

function cancelRename() {
  editingId.value = null
}

const rtf = new Intl.RelativeTimeFormat('es', { numeric: 'auto' })

function ago(ts: number) {
  const mins = Math.round((ts - Date.now()) / 60000)
  if (mins > -1) return 'ahora'
  if (mins > -60) return rtf.format(mins, 'minute')
  const hours = Math.round(mins / 60)
  if (hours > -24) return rtf.format(hours, 'hour')
  return rtf.format(Math.round(hours / 24), 'day')
}

const { confirm } = useConfirm()

async function remove(chat: Chat) {
  const ok = await confirm({
    title: '¿Eliminar este chat?',
    message: `Se borrará "${chat.title}" con todos sus mensajes. Esta acción no se puede deshacer.`,
    confirmText: 'Eliminar',
    danger: true
  })
  if (ok) emit('delete', chat.id)
}

function pick(id: string) {
  emit('select', id)
  // En pantallas chicas el sidebar se cierra al elegir un chat
  if (window.matchMedia('(max-width: 768px)').matches) emit('toggle')
}

function goHome() {
  emit('home')
  // En pantallas chicas el sidebar se cierra, igual que al elegir un chat
  if (window.matchMedia('(max-width: 768px)').matches) emit('toggle')
}
</script>

<template>
  <div v-if="open" class="backdrop" @click="emit('toggle')" />
  <aside class="sidebar" :class="{ open }">
    <div class="top">
      <div class="brand" :class="{ compact: !open }">
        <!-- Logo según el tema (letras blancas en oscuro, negras en claro).
             Los dos están superpuestos y se funden al cambiar de tema. -->
        <button v-if="open" type="button" class="logo-stack" title="Ir al inicio" aria-label="Tuniche — ir al inicio" @click="goHome">
          <img class="logo" :class="{ visible: theme === 'dark' }" src="/logo-dark.png" alt="">
          <img class="logo" :class="{ visible: theme === 'light' }" src="/logo-light.png" alt="">
          <span class="version">v{{ version }}</span>
        </button>
        <button class="icon-btn" :title="open ? 'Contraer' : 'Expandir'" @click="emit('toggle')">
          <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8">
            <rect x="3" y="4" width="18" height="16" rx="3" />
            <path d="M9 4v16" />
          </svg>
        </button>
      </div>
      <button class="new-btn" :class="{ compact: !open }" title="Nuevo chat" @click="emit('new')">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M12 5v14M5 12h14" />
        </svg>
        <span v-if="open">Nuevo chat</span>
      </button>
    </div>

    <nav v-if="open" class="list">
      <p class="section">Historial</p>
      <!-- Los chats nuevos entran desde la izquierda, los borrados se cierran y el resto se reacomoda -->
      <TransitionGroup name="hist">
      <div
        v-for="(chat, i) in chats.filter(c => c.messages.length)"
        :key="chat.id"
        :style="{ '--i': i }"
        class="item"
        :class="{ active: chat.id === activeId }"
        role="button"
        tabindex="0"
        @click="editingId !== chat.id && pick(chat.id)"
        @keydown.enter.self="pick(chat.id)"
      >
        <input
          v-if="editingId === chat.id"
          ref="editInput"
          v-model="editTitle"
          class="title-input"
          maxlength="80"
          @click.stop
          @keydown.enter.prevent="saveRename"
          @keydown.esc.prevent="cancelRename"
          @blur="saveRename"
        >
        <div v-else class="item-text" @dblclick.stop="startRename(chat)">
          <span class="title">{{ chat.title }}</span>
          <span class="meta">
            <span v-if="busyIds.includes(chat.id)" class="dot" />
            {{ busyIds.includes(chat.id) ? 'Consultando…' : ago(chat.updatedAt) }}
          </span>
        </div>
        <button v-if="editingId !== chat.id" class="action" title="Cambiar título" @click.stop="startRename(chat)">
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8">
            <path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16v4zM13.5 6.5l4 4" />
          </svg>
        </button>
        <button v-if="editingId !== chat.id" class="action delete" title="Eliminar chat" @click.stop="remove(chat)">
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8">
            <path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3" />
          </svg>
        </button>
      </div>
      </TransitionGroup>
    </nav>

    <div class="bottom">
      <!-- Solo aparece cuando el navegador permite instalar la app -->
      <button
        v-if="canInstall"
        class="theme-btn install"
        :class="{ compact: !open }"
        title="Instalar como aplicación"
        @click="emit('install')"
      >
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <rect x="6" y="2" width="12" height="20" rx="2.5" />
          <path d="M12 7v7M9 11l3 3 3-3" />
        </svg>
        <span v-if="open">Instalar app</span>
      </button>
      <!-- Panel de administración (solo administradores) -->
      <button v-if="isAdmin" class="theme-btn" :class="{ compact: !open }" title="Administración" @click="emit('admin')">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />
        </svg>
        <span v-if="open">Administración</span>
      </button>
      <!-- Solicitudes a Tuniche y sus respuestas -->
      <button class="theme-btn requests" :class="{ compact: !open }" title="Feedback a Tuniche" @click="emit('requests')">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M4 5h16a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-7l-5 4v-4H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z" />
        </svg>
        <span v-if="open">Feedback</span>
        <span v-if="requestsBadge" class="req-badge" :class="{ dot: !open }">{{ open ? requestsBadge : '' }}</span>
      </button>
      <button
        class="theme-btn"
        :class="{ compact: !open }"
        :title="theme === 'dark' ? 'Cambiar a tema claro' : 'Cambiar a tema oscuro'"
        @click="emit('theme')"
      >
        <!-- Sol en tema oscuro (pasar a claro), luna en tema claro -->
        <svg v-if="theme === 'dark'" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8">
          <circle cx="12" cy="12" r="4" />
          <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
        </svg>
        <svg v-else viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8">
          <path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" />
        </svg>
        <span v-if="open">{{ theme === 'dark' ? 'Tema claro' : 'Tema oscuro' }}</span>
      </button>

      <!-- Usuario conectado y salida -->
      <div v-if="userName" class="user" :class="{ compact: !open }">
        <span class="avatar" :title="userName">{{ userName.charAt(0).toUpperCase() }}</span>
        <span v-if="open" class="user-name">{{ userName }}</span>
        <button v-if="open" type="button" class="logout" title="Cerrar sesión" aria-label="Cerrar sesión" @click="emit('logout')">
          <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3M10 17l5-5-5-5M15 12H4" />
          </svg>
        </button>
      </div>
    </div>
  </aside>
</template>

<style scoped>
.sidebar {
  flex-shrink: 0;
  width: 60px;
  height: 100dvh;
  display: flex;
  flex-direction: column;
  background: var(--sidebar-bg);
  border-right: 1px solid var(--sidebar-border);
  transition: width var(--dur-2) var(--ease);
  overflow: hidden;
}

.sidebar.open {
  width: 270px;
}

.top {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 10px;
}

.brand {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 0 8px 4px;
}

.brand.compact {
  padding: 0;
}

.logo-stack {
  display: grid;
  padding: 0;
  border: none;
  background: transparent;
  cursor: pointer;
}

.logo {
  grid-area: 1 / 1;
  display: block;
  height: 56px;
  width: auto;
  max-width: 180px;
  object-fit: contain;
  opacity: 0;
}

.logo.visible {
  opacity: 1;
}

.version {
  grid-area: 2 / 1;
  justify-self: center;
  margin-top: 2px;
  font-size: 11px;
  letter-spacing: 0.04em;
  color: var(--muted);
}

.icon-btn,
.new-btn {
  display: flex;
  align-items: center;
  gap: 10px;
  background: transparent;
  color: var(--text-2);
  border: none;
  border-radius: 10px;
  cursor: pointer;
  font-size: 14px;
}

.icon-btn {
  width: 40px;
  height: 40px;
  justify-content: center;
}

.icon-btn:hover {
  background: var(--field);
}

.new-btn {
  height: 40px;
  padding: 0 12px;
  background: var(--field);
  /* Sin borde ni sombra: solo el fondo */
  border: none;
  white-space: nowrap;
  transition: transform var(--dur-1) var(--ease), background var(--dur-1) var(--ease);
}

.new-btn.compact {
  width: 40px;
  padding: 0;
  justify-content: center;
}

.new-btn:hover {
  background: var(--hover);
}

.new-btn:active {
  transform: translateY(1px);
}

.user {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 6px;
  padding: 8px 4px 2px 6px;
  border-top: 1px solid var(--sidebar-border);
}

.user.compact {
  justify-content: center;
  padding: 8px 0 2px;
}

.avatar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border-radius: 50%;
  background: var(--accent);
  color: var(--accent-text);
  font-size: 13px;
  font-weight: 700;
}

.user-name {
  flex: 1;
  min-width: 0;
  font-size: 14px;
  color: var(--text-1);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.logout {
  flex-shrink: 0;
  display: flex;
  padding: 7px;
  background: transparent;
  color: var(--muted);
  border: none;
  border-radius: 8px;
  cursor: pointer;
}

.logout:hover {
  color: var(--danger);
  background: var(--danger-bg);
}

.bottom {
  margin-top: auto;
  padding: 10px;
  border-top: 1px solid var(--sidebar-border);
}

.theme-btn {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  height: 40px;
  padding: 0 12px;
  background: transparent;
  color: var(--text-2);
  border: none;
  border-radius: 10px;
  font-size: 14px;
  white-space: nowrap;
  cursor: pointer;
}

.theme-btn.requests {
  position: relative;
}

.req-badge {
  margin-left: auto;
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

.req-badge.dot {
  position: absolute;
  top: 7px;
  right: 7px;
  min-width: 9px;
  width: 9px;
  height: 9px;
  padding: 0;
}

.theme-btn.install {
  color: var(--text);
  font-weight: 500;
}

.theme-btn.compact {
  width: 40px;
  padding: 0;
  justify-content: center;
}

.theme-btn:hover {
  background: var(--field);
  color: var(--text);
}

.list {
  position: relative;
  flex: 1;
  overflow-y: auto;
  padding: 0 10px 16px;
}

.section {
  margin: 8px 6px;
  font-size: 12px;
  color: var(--muted-2);
  text-transform: uppercase;
  letter-spacing: 0.04em;
}

.item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 8px 8px 12px;
  border-radius: 10px;
  cursor: pointer;
  color: var(--text-2);
}

.item:hover {
  background: var(--hover-soft);
}

.item {
  position: relative;
  transition: background var(--dur-1) var(--ease), color var(--dur-1) var(--ease);
}

/* Marca del chat abierto: una barrita verde que crece a la izquierda */
.item::before {
  content: '';
  position: absolute;
  left: 3px;
  top: 50%;
  width: 3px;
  height: 18px;
  margin-top: -9px;
  border-radius: 3px;
  background: var(--tuniche-verde, #46a94c);
  transform: scaleY(0);
  transition: transform 0.3s var(--ease-pop);
}

.item.active::before {
  transform: scaleY(1);
}

/* Al abrir el menú, el historial entra en cascada */
.list .item {
  animation: mv-deslizar 0.4s var(--ease) both;
  animation-delay: calc(min(var(--i, 0), 12) * 30ms);
}

.hist-move,
.hist-enter-active,
.hist-leave-active {
  transition: transform 0.35s var(--ease), opacity 0.35s var(--ease);
}

.hist-enter-from {
  opacity: 0;
  transform: translateX(-12px);
}

.hist-leave-to {
  opacity: 0;
  transform: translateX(-24px);
}

/* El que se va deja de ocupar lugar para que los de abajo suban */
.hist-leave-active {
  position: absolute;
  left: 10px;
  right: 10px;
}

.item.active {
  background: var(--item-active);
  color: var(--text);
}

.item-text {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.title {
  font-size: 14px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--muted-2);
}

.dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--ok);
}

.title-input {
  flex: 1;
  min-width: 0;
  background: var(--sidebar-bg);
  color: var(--text);
  border: 1px solid var(--border-focus);
  border-radius: 8px;
  padding: 6px 8px;
  font-size: 14px;
  font-family: inherit;
  outline: none;
}

.action {
  flex-shrink: 0;
  display: flex;
  background: transparent;
  border: none;
  color: var(--muted-2);
  padding: 6px;
  border-radius: 8px;
  cursor: pointer;
  opacity: 0;
}

.item:hover .action,
.item.active .action,
.action:focus-visible {
  opacity: 1;
}

.action:hover {
  color: var(--text);
  background: var(--hover-strong);
}

.delete:hover {
  color: var(--danger);
  background: var(--danger-bg);
}

.backdrop {
  display: none;
}

/* Pantallas chicas: el sidebar se superpone y se oculta al contraerse */
@media (max-width: 768px) {
  .sidebar {
    position: fixed;
    inset: 0 auto 0 0;
    z-index: 20;
    width: 0;
    border-right: none;
  }

  .sidebar.open {
    width: min(280px, 85vw);
    border-right: 1px solid var(--sidebar-border);
  }

  .backdrop {
    display: block;
    position: fixed;
    inset: 0;
    z-index: 19;
    background: var(--backdrop);
  }

  .action {
    opacity: 1;
  }
}
</style>
