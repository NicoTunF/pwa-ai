<script setup lang="ts">
// Temas de la portada: por cada tema, preguntas sugeridas listas para enviar, y las herramientas.
// Se ven como sugerencias (píldoras de contorno con una flecha), distintas de las cifras de arriba.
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
  <div class="home-topics" :class="{ narrow }">
    <p class="label">Sugerencias para empezar</p>
    <div class="topics">
      <section v-for="(t, ti) in topics" :key="t.title" class="topic" :style="{ '--i': ti }" :class="{ open: !narrow || abierto === t.title }">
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
            v-for="(item, ii) in t.items"
            :key="item.label"
            :style="{ '--j': ii }"
            type="button"
            class="item"
            :disabled="disabled"
            :title="'question' in item ? 'Preguntar: ' + item.question : item.label"
            @click="usar(item)"
          >
            <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path v-if="'question' in item" d="M7 17L17 7M9 7h8v8" />
              <path v-else d="M4 7h10M18 7h2M4 17h2M10 17h10M16 5v4M8 15v4" />
            </svg>
            <span>{{ item.label }}</span>
          </button>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.home-topics {
  width: 100%;
}

.label {
  margin: 0 0 8px 2px;
  font-size: 12px;
  color: var(--muted);
  text-align: left;
}

.topics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px 12px;
  width: 100%;
}

/* Sin caja: el tema es solo un rótulo y debajo van sus sugerencias */
.topic {
  min-width: 0;
  text-align: left;
}

.topic-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  margin: 0 0 6px;
  padding: 0 2px;
  background: transparent;
  border: none;
  color: var(--text-3);
  font: inherit;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  text-align: left;
}

.items {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
}

/* Cada sugerencia: píldora de contorno punteado con una flecha, como una pregunta lista para enviar */
.item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 5px 11px 5px 9px;
  background: transparent;
  border: 1px dashed var(--border-strong);
  border-radius: 999px;
  color: var(--text-3);
  font: inherit;
  font-size: 13px;
  line-height: 1.3;
  text-align: left;
  cursor: pointer;
  transition: background var(--dur-1) var(--ease), color var(--dur-1) var(--ease), border-color var(--dur-1) var(--ease), transform 0.15s var(--ease);
}

.item svg {
  flex-shrink: 0;
  color: var(--muted);
  transition: transform 0.25s var(--ease-pop), color var(--dur-1) var(--ease);
}

.item:hover:not(:disabled) svg {
  transform: translate(2px, -2px);
  color: var(--tuniche-verde, #46a94c);
}

.item:active:not(:disabled) {
  transform: scale(0.97);
}

/* Entrada en cascada: cada tema y luego sus sugerencias */
.topic {
  animation: mv-subir var(--dur-2) var(--ease) both;
  animation-delay: calc(var(--i, 0) * 80ms + 250ms);
}

.item {
  animation: mv-pop 0.4s var(--ease-pop) both;
  animation-delay: calc(var(--i, 0) * 80ms + var(--j, 0) * 50ms + 330ms);
}

/* Celular: al abrir un tema, sus sugerencias aparecen sin esperar */
.narrow .item {
  animation-delay: calc(var(--j, 0) * 50ms);
}

.item span {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.item:hover:not(:disabled) {
  background: var(--hover);
  border-style: solid;
  border-color: var(--border-focus);
  color: var(--text);
}

.item:focus-visible,
.topic-title:focus-visible {
  outline: 2px solid var(--border-focus);
  outline-offset: 2px;
}

.item:disabled {
  cursor: default;
  opacity: 0.55;
}

/* Celular: una columna, temas plegados */
.narrow .topics {
  grid-template-columns: minmax(0, 1fr);
  gap: 0;
}

.narrow .topic {
  border-bottom: 1px solid var(--border);
}

.narrow .topic-title {
  margin: 0;
  padding: 12px 4px;
  font-size: 12px;
  cursor: pointer;
}

.narrow .items {
  padding: 0 2px 12px;
}

.narrow .item {
  padding: 7px 12px 7px 10px;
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
