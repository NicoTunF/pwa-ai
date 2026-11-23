<script setup lang="ts">
// Sugerencias sobre el campo de texto, dentro de un chat: hasta cinco preguntas, las que este usuario
// más repite. Se ven como sugerencias (píldoras de contorno, con una flecha), no como botones de acción.
const props = defineProps<{
  items: { question: string, propia: boolean }[]
  disabled?: boolean
}>()

// Bajo cada respuesta ya hay "Sugerencias" para seguir esa consulta; estas son otra cosa: preguntas nuevas
const etiqueta = computed(() => (props.items.some(s => s.propia) ? 'Sueles preguntar' : 'Prueba con'))

const emit = defineEmits<{
  use: [question: string]
}>()
</script>

<template>
  <div class="tags suggestions" :aria-label="etiqueta">
    <span class="label">{{ etiqueta }}</span>
    <button
      v-for="s in items"
      :key="s.question"
      type="button"
      class="suggestion"
      :disabled="disabled"
      :title="(s.propia ? 'Sueles preguntar: ' : 'Prueba con: ') + s.question"
      @click="emit('use', s.question)"
    >
      <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M7 17L17 7M9 7h8v8" />
      </svg>
      <span>{{ s.question }}</span>
    </button>
  </div>
</template>

<style scoped>
.suggestions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.label {
  margin-right: 2px;
  font-size: 12px;
  color: var(--muted);
}

.suggestion {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 300px;
  padding: 5px 11px 5px 9px;
  background: transparent;
  border: 1px dashed var(--border-strong);
  border-radius: 999px;
  color: var(--text-3);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
  transition: background var(--dur-1) var(--ease), color var(--dur-1) var(--ease), border-color var(--dur-1) var(--ease);
}

.suggestion svg {
  flex-shrink: 0;
  color: var(--muted);
}

.suggestion span {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.suggestion:hover:not(:disabled) {
  background: var(--hover);
  border-style: solid;
  border-color: var(--border-focus);
  color: var(--text);
}

.suggestion:focus-visible {
  outline: 2px solid var(--border-focus);
  outline-offset: 2px;
}

.suggestion:disabled {
  cursor: default;
  opacity: 0.55;
}

@media (max-width: 768px) {
  .suggestion {
    max-width: 100%;
  }
}
</style>
