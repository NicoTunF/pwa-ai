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
        <span v-for="(f, i) in answer.filters" :key="f" class="chip" :style="{ '--i': i }">{{ f }}</span>
      </div>
    </header>

    <RichText v-if="answer.lead" class="lead" :text="answer.lead" :streaming="streaming" />

    <div v-if="answer.stats?.length" class="stats">
      <div v-for="(s, i) in answer.stats" :key="s.label" class="stat" :style="{ '--i': i }">
        <CifraAnimada class="stat-value" :valor="s.value" />
        <span class="stat-label">{{ s.label }}</span>
      </div>
    </div>

    <dl v-if="answer.details?.length" class="details">
      <div v-for="(d, i) in answer.details" :key="d.label" class="detail" :style="{ '--i': i }">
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
        v-for="(s, i) in answer.suggestions"
        :key="s.label"
        :style="{ '--i': i }"
        type="button"
        :disabled="disabled || streaming"
        :class="{ quitar: /^quitar/i.test(s.label) }"
        :title="s.question"
        @click="emit('ask', s.question)"
      >
        <svg v-if="/^quitar/i.test(s.label)" viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
          <path d="M6 6l12 12M18 6L6 18" />
        </svg>
        <svg v-else viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M7 17L17 7M9 7h8v8" />
        </svg>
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

/* Las partes de la respuesta entran en orden: título, texto, cifras, tabla, sugerencias */
.answer > * {
  animation: mv-subir var(--dur-2) var(--ease) both;
}

.answer > :nth-child(2) { animation-delay: 60ms; }
.answer > :nth-child(3) { animation-delay: 120ms; }
.answer > :nth-child(4) { animation-delay: 180ms; }
.answer > :nth-child(5) { animation-delay: 240ms; }
.answer > :nth-child(n + 6) { animation-delay: 300ms; }

.chip {
  animation: mv-pop 0.35s var(--ease-pop) both;
  animation-delay: calc(min(var(--i, 0), 8) * 60ms + 150ms);
}

.stat,
.detail {
  animation: mv-subir var(--dur-2) var(--ease) both;
  animation-delay: calc(min(var(--i, 0), 8) * 70ms + 140ms);
}

.suggestions button {
  animation: mv-pop 0.4s var(--ease-pop) both;
  animation-delay: calc(min(var(--i, 0), 8) * 60ms + 350ms);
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
  font-size: 18px;
  font-weight: 600;
  letter-spacing: -0.01em;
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
  margin: -4px 0 0;
  color: var(--text-1);
  line-height: 1.6;
}

/* Cifras sueltas en una fila, sin caja: la cifra grande y su nombre debajo */
.stats {
  display: flex;
  flex-wrap: wrap;
  gap: 14px 40px;
  padding: 6px 0 2px;
}

.stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.stat-value {
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}

.stat-label {
  font-size: 12px;
  color: var(--muted);
}

/* Ficha de pares etiqueta / valor, también sin caja; una línea fina la separa de las cifras */
.details {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 40px;
  margin: 0;
  padding: 12px 0 2px;
  border-top: 1px solid var(--border);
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
  gap: 8px;
  padding-top: 4px;
}

.suggestions-label {
  width: 100%;
  font-size: 12px;
  font-weight: 500;
  color: var(--muted);
}

/* Píldoras suaves, rellenas, sin borde; la flecha indica "preguntar esto" */
.suggestions button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  box-sizing: border-box;
  background: var(--chip-bg);
  color: var(--text-1b);
  border: 1px solid transparent;
  border-radius: 999px;
  padding: 0 14px 0 11px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, border-color 0.15s, transform 0.2s var(--ease), box-shadow 0.2s var(--ease);
}

.suggestions button svg {
  color: var(--tuniche-verde, #46a94c);
  flex-shrink: 0;
  transition: transform 0.25s var(--ease-pop);
}

/* Al pasar: se levanta un poco y la flecha apunta hacia donde va */
.suggestions button:hover:not(:disabled) {
  color: var(--text);
  border-color: var(--border-strong);
  transform: translateY(-1px);
  box-shadow: 0 4px 12px rgb(0 0 0 / 12%);
}

.suggestions button:hover:not(:disabled) svg {
  transform: translate(2px, -2px);
}

.suggestions button.quitar:hover:not(:disabled) svg {
  transform: rotate(90deg);
}

.suggestions button:active:not(:disabled) {
  transform: scale(0.96);
  box-shadow: none;
}

/* "Quitar filtros" es otra clase de acción: más discreta */
.suggestions button.quitar {
  background: transparent;
  border-color: var(--border);
  color: var(--muted);
}

.suggestions button.quitar svg {
  color: currentColor;
}

.suggestions button.quitar:hover:not(:disabled) {
  color: var(--text);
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
