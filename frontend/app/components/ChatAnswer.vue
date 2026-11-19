<script setup lang="ts">
import type { Answer } from '~/composables/useChats'

defineProps<{
  answer: Answer
  disabled?: boolean
  // La respuesta sigue llegando: el texto se va escribiendo
  streaming?: boolean
}>()

const emit = defineEmits<{
  ask: [question: string]
}>()
</script>

<template>
  <div class="answer">
    <header class="head">
      <h3 class="title">{{ answer.title }}</h3>
      <div v-if="answer.filters?.length" class="filters">
        <span v-for="f in answer.filters" :key="f" class="chip">{{ f }}</span>
      </div>
    </header>

    <RichText v-if="answer.lead" class="lead" :text="answer.lead" :streaming="streaming" />

    <div v-if="answer.stats?.length" class="stats">
      <div v-for="s in answer.stats" :key="s.label" class="stat">
        <span class="stat-value">{{ s.value }}</span>
        <span class="stat-label">{{ s.label }}</span>
      </div>
    </div>

    <dl v-if="answer.details?.length" class="details">
      <div v-for="d in answer.details" :key="d.label" class="detail">
        <dt>{{ d.label }}</dt>
        <dd>{{ d.value }}</dd>
      </div>
    </dl>

    <ul v-if="answer.points?.length" class="points">
      <li v-for="(p, i) in answer.points" :key="i">{{ p }}</li>
    </ul>

    <!-- Tabla de datos (la pone el chat) -->
    <slot />

    <footer v-if="answer.suggestions?.length" class="suggestions">
      <span class="suggestions-label">Sugerencias</span>
      <button
        v-for="s in answer.suggestions"
        :key="s.label"
        type="button"
        :disabled="disabled || streaming"
        @click="emit('ask', s.question)"
      >
        {{ s.label }}
      </button>
    </footer>
  </div>
</template>

<style scoped>
.answer {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

/* Cuando llega la respuesta (reemplaza a los puntitos), aparece con un fundido suave */
.answer {
  animation: answer-in var(--dur-2) var(--ease) both;
}

@keyframes answer-in {
  from { opacity: 0; transform: translateY(6px); }
  to { opacity: 1; transform: none; }
}

@media (prefers-reduced-motion: reduce) {
  .answer {
    animation: none;
  }
}

.head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
}

.title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--text);
}

.filters {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip {
  font-size: 12px;
  color: var(--text-2);
  background: var(--chip-bg);
  border: 1px solid var(--chip-border);
  border-radius: 999px;
  padding: 3px 10px;
}

.lead {
  margin: -6px 0 0;
  color: var(--text-3);
}

/* Cifras en una sola franja, separadas por líneas */
.stats {
  display: flex;
  flex-wrap: wrap;
  background: var(--panel-2);
  border: 1px solid var(--border);
  border-radius: 10px;
}

.stat {
  flex: 1 1 110px;
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 8px 14px;
  border-left: 1px solid var(--border);
}

.stat:first-child {
  border-left: none;
}

.stat-value {
  font-size: 17px;
  font-weight: 600;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}

.stat-label {
  font-size: 12px;
  color: var(--muted);
}

/* Ficha en dos columnas de pares etiqueta / valor */
.details {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px 20px;
  margin: 0;
  padding: 12px 14px;
  background: var(--panel-2);
  border: 1px solid var(--border);
  border-radius: 10px;
  font-size: 14px;
}

.detail {
  min-width: 0;
}

.details dt {
  font-size: 12px;
  color: var(--muted);
}

.details dd {
  margin: 1px 0 0;
  color: var(--text-1);
  overflow-wrap: anywhere;
}

.points {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  color: var(--text-1b);
}

.points li::marker {
  color: var(--muted-2);
}

.suggestions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.suggestions-label {
  font-size: 12px;
  color: var(--muted-2);
  margin-right: 4px;
}

.suggestions button {
  background: transparent;
  color: var(--text-1b);
  border: 1px solid var(--border-strong);
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 13px;
  cursor: pointer;
}

.suggestions button:hover:not(:disabled) {
  background: var(--hover);
  border-color: var(--border-focus);
}

.suggestions button:disabled {
  opacity: 0.5;
  cursor: default;
}

@media (max-width: 768px) {
  .stat {
    flex-basis: 40%;
  }

  .stat:nth-child(odd) {
    border-left: none;
  }
}
</style>
