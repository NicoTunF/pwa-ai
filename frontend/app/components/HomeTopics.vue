<script setup lang="ts">
// Temas de la portada: una tarjeta por tema con preguntas listas para enviar, y las herramientas.
// En pantallas chicas las tarjetas se pliegan y se abre una a la vez.
export type TopicItem =
  | { label: string, question: string }
  | { label: string, tool: 'dates' | 'compare' }
export interface Topic { title: string, items: TopicItem[] }

const props = defineProps<{
  topics: Topic[]
  narrow?: boolean
  disabled?: boolean
}>()

const emit = defineEmits<{
  ask: [question: string]
  tool: [tool: 'dates' | 'compare']
}>()

// En el celular parte abierto el primer tema, para que se vea que hay preguntas dentro
const abierto = ref<string | null>(props.topics[0]?.title ?? null)

function alternar(titulo: string) {
  abierto.value = abierto.value === titulo ? null : titulo
}

function usar(item: TopicItem) {
  if (props.disabled) return
  if ('tool' in item) emit('tool', item.tool)
  else emit('ask', item.question)
}
</script>

<template>
  <div class="topics" :class="{ narrow }">
    <section v-for="t in topics" :key="t.title" class="topic" :class="{ open: !narrow || abierto === t.title }">
      <component
        :is="narrow ? 'button' : 'h3'"
        class="topic-title"
        :type="narrow ? 'button' : undefined"
        :aria-expanded="narrow ? abierto === t.title : undefined"
        @click="narrow && alternar(t.title)"
      >
        {{ t.title }}
        <svg v-if="narrow" class="chev" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M6 9l6 6 6-6" />
        </svg>
      </component>
      <div v-if="!narrow || abierto === t.title" class="items">
        <button
          v-for="item in t.items"
          :key="item.label"
          type="button"
          class="item"
          :disabled="disabled"
          :title="'question' in item ? item.question : item.label"
          @click="usar(item)"
        >
          {{ item.label }}
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.topics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  width: 100%;
}

.topic {
  min-width: 0;
  padding: 10px 8px 8px;
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 14px;
  text-align: left;
}

.topic-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  margin: 0;
  padding: 0 6px 4px;
  background: transparent;
  border: none;
  color: var(--text);
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  text-align: left;
}

.items {
  display: flex;
  flex-direction: column;
}

.item {
  width: 100%;
  padding: 5px 6px;
  background: transparent;
  border: none;
  border-radius: 8px;
  color: var(--text-3);
  font: inherit;
  font-size: 13px;
  line-height: 1.35;
  text-align: left;
  cursor: pointer;
  transition: background var(--dur-1) var(--ease), color var(--dur-1) var(--ease);
}

.item:hover:not(:disabled) {
  background: var(--hover);
  color: var(--text);
}

.item:focus-visible,
.topic-title:focus-visible {
  outline: 2px solid var(--border-focus);
  outline-offset: 1px;
}

.item:disabled {
  cursor: default;
  opacity: 0.6;
}

/* Celular: una columna, temas plegados */
.topics.narrow {
  grid-template-columns: minmax(0, 1fr);
  gap: 6px;
}

.topics.narrow .topic {
  padding: 0;
  border-radius: 12px;
}

.topics.narrow .topic-title {
  padding: 11px 12px;
  font-size: 14px;
  cursor: pointer;
}

.topics.narrow .items {
  padding: 0 6px 8px;
}

.topics.narrow .item {
  padding: 8px 6px;
  font-size: 14px;
}

.chev {
  color: var(--muted);
  transition: transform var(--dur-1) var(--ease);
}

.topic.open .chev {
  transform: rotate(180deg);
}
</style>
