<script setup lang="ts">
const { state, close } = useConfirm()
const cancelBtn = ref<HTMLButtonElement>()

// Al abrirse, el foco queda en "Cancelar" para no borrar algo por error con Enter
watch(state, (s) => {
  if (s) nextTick(() => cancelBtn.value?.focus())
})

function onKey(e: KeyboardEvent) {
  if (!state.value) return
  if (e.key === 'Escape') {
    e.preventDefault()
    close(null)
  }
}

onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <Transition name="confirm">
    <div v-if="state" class="overlay" @click.self="close(null)">
      <div class="dialog" role="alertdialog" aria-modal="true" :aria-label="state.title">
        <div class="icon" :class="{ danger: state.danger }">
          <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path v-if="state.icon === 'download'" d="M12 4v11M7 10l5 5 5-5M5 20h14" />
            <path v-else-if="state.danger" d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3" />
            <template v-else>
              <circle cx="12" cy="12" r="9" />
              <path d="M12 8v5M12 16h.01" />
            </template>
          </svg>
        </div>
        <h2 class="title">{{ state.title }}</h2>
        <p v-if="state.message" class="message">{{ state.message }}</p>

        <!-- Elección entre varias opciones -->
        <div v-if="state.choices" class="choices">
          <button
            v-for="c in state.choices"
            :key="c.value"
            type="button"
            class="choice"
            @click="close(c.value)"
          >
            <span class="choice-label">{{ c.label }}</span>
            <span v-if="c.hint" class="choice-hint">{{ c.hint }}</span>
          </button>
        </div>

        <div class="actions">
          <button ref="cancelBtn" type="button" class="ghost" @click="close(null)">
            {{ state.cancelText ?? 'Cancelar' }}
          </button>
          <button v-if="!state.choices" type="button" :class="{ danger: state.danger }" @click="close('ok')">
            {{ state.confirmText ?? 'Aceptar' }}
          </button>
        </div>
      </div>
    </div>
  </Transition>
</template>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  z-index: 50;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  background: var(--backdrop);
  backdrop-filter: blur(2px);
}

.dialog {
  width: 100%;
  max-width: 380px;
  padding: 22px 22px 18px;
  background: var(--panel);
  border: 1px solid var(--border-2);
  border-radius: 14px;
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.35);
}

.icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  margin-bottom: 12px;
  border-radius: 10px;
  background: var(--chip-bg);
  color: var(--text-2);
}

.icon.danger {
  background: var(--danger-bg);
  color: var(--danger);
}

.title {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
  color: var(--text);
}

.message {
  margin: 6px 0 0;
  font-size: 14px;
  line-height: 1.45;
  color: var(--muted);
  overflow-wrap: anywhere;
}

.choices {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 16px;
}

.choice {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  width: 100%;
  padding: 11px 14px;
  background: var(--panel-2);
  color: var(--text);
  border: 1px solid var(--border-strong);
  border-radius: 11px;
  text-align: left;
  font-weight: 500;
}

.choice:hover {
  filter: none;
  background: var(--hover);
  border-color: var(--border-focus);
}

.choice-label {
  font-size: 14px;
  font-weight: 600;
}

.choice-hint {
  font-size: 12px;
  font-weight: 400;
  color: var(--muted);
}

.actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 20px;
}

button {
  background: var(--accent);
  color: var(--accent-text);
  border: 1px solid transparent;
  border-radius: 9px;
  padding: 8px 16px;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  transition: filter var(--dur-1) var(--ease), background var(--dur-1) var(--ease), border-color var(--dur-1) var(--ease);
}

button:hover {
  filter: brightness(0.95);
}

button.ghost {
  background: transparent;
  color: var(--text-2);
  border-color: var(--border-strong);
  font-weight: 500;
}

button.ghost:hover {
  background: var(--hover);
  filter: none;
}

button.danger {
  background: #d93d3d;
  color: #fff;
}

button:focus-visible {
  outline: 2px solid var(--border-focus);
  outline-offset: 2px;
}

/* Entrada/salida: el fondo se funde y la caja aparece con un leve zoom */
.confirm-enter-active,
.confirm-leave-active {
  transition: opacity var(--dur-2) var(--ease);
}

.confirm-enter-active .dialog,
.confirm-leave-active .dialog {
  transition: transform var(--dur-2) var(--ease), opacity var(--dur-2) var(--ease);
}

.confirm-leave-active,
.confirm-leave-active .dialog {
  transition-duration: var(--dur-1);
}

.confirm-enter-from,
.confirm-leave-to {
  opacity: 0;
}

.confirm-enter-from .dialog,
.confirm-leave-to .dialog {
  transform: translateY(8px) scale(0.96);
  opacity: 0;
}

@media (prefers-reduced-motion: reduce) {
  .confirm-enter-active,
  .confirm-leave-active,
  .confirm-enter-active .dialog,
  .confirm-leave-active .dialog {
    transition: none;
  }
}
</style>
