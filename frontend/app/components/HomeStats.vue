<script setup lang="ts">
// Cifras de la portada: lo que el usuario ve al abrir la app, sin preguntar. Cada una abre su detalle en el chat.
export interface Cifra { label: string, value: string, question: string }

defineProps<{
  cifras: Cifra[]
  disabled?: boolean
}>()

const emit = defineEmits<{
  ask: [question: string]
}>()
</script>

<template>
  <div class="stats" :class="'n' + cifras.length">
    <button
      v-for="(c, i) in cifras"
      :key="c.label"
      :style="{ '--i': i }"
      type="button"
      class="stat"
      :disabled="disabled"
      :title="c.question"
      @click="emit('ask', c.question)"
    >
      <strong><CifraAnimada :valor="c.value" /></strong>
      <span>{{ c.label }}</span>
    </button>
  </div>
</template>

<style scoped>
.stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  width: 100%;
}

.stats.n3 {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.stats.n2,
.stats.n1 {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.stat {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 3px;
  min-width: 0;
  padding: 12px 8px;
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 14px;
  color: var(--text);
  font: inherit;
  cursor: pointer;
  transition: background var(--dur-1) var(--ease), border-color var(--dur-1) var(--ease), transform var(--dur-1) var(--ease), box-shadow var(--dur-1) var(--ease);
}

.stat:hover:not(:disabled) {
  background: var(--hover);
  border-color: var(--border-strong);
  transform: translateY(-2px);
  box-shadow: 0 8px 20px rgb(0 0 0 / 14%);
}

/* Las cifras de la portada entran una tras otra */
.stat {
  animation: mv-subir var(--dur-2) var(--ease) both;
  animation-delay: calc(var(--i, 0) * 70ms + 150ms);
}

.stat:active:not(:disabled) {
  transform: scale(0.98);
}

.stat:focus-visible {
  outline: 2px solid var(--border-focus);
  outline-offset: 2px;
}

.stat:disabled {
  cursor: default;
  opacity: 0.6;
}

.stat strong {
  font-size: 20px;
  font-weight: 600;
  line-height: 1.2;
  white-space: nowrap;
}

.stat > span {
  max-width: 100%;
  font-size: 12px;
  color: var(--text-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

@media (max-width: 768px) {
  .stats,
  .stats.n3 {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }

  .stat {
    padding: 10px 6px;
  }

  .stat strong {
    font-size: 18px;
  }
}
</style>
