<script setup lang="ts">
// Texto de una respuesta con formato simple: párrafos, listas con guion y **negritas**.
// Se arma con nodos (no con HTML crudo), así que lo que escriba el modelo nunca se ejecuta.
import type { VNode } from 'vue'

const props = defineProps<{
  text: string
  // Mientras el texto sigue llegando se muestra un cursor al final
  streaming?: boolean
}>()

type Block = { kind: 'p', lines: string[] } | { kind: 'ul' | 'ol', items: string[] }

const blocks = computed<Block[]>(() => {
  const out: Block[] = []
  for (const raw of props.text.replace(/\r/g, '').split('\n')) {
    const line = raw.trim()
    if (!line) {
      out.push({ kind: 'p', lines: [] })
      continue
    }
    const bullet = line.match(/^[-*•]\s+(.*)$/)
    const numbered = line.match(/^\d{1,2}[.)]\s+(.*)$/)
    const last = out.at(-1)
    if (bullet || numbered) {
      const kind = bullet ? 'ul' : 'ol'
      const text = (bullet ?? numbered)![1]!
      if (last?.kind === kind) last.items.push(text)
      else out.push({ kind, items: [text] })
    } else if (last?.kind === 'p') {
      last.lines.push(line)
    } else {
      out.push({ kind: 'p', lines: [line] })
    }
  }
  return out.filter(b => b.kind !== 'p' || b.lines.length)
})

// **negrita** → <strong>; un "**" sin cerrar (texto a medio llegar) se muestra tal cual
function inline(text: string): (VNode | string)[] {
  const parts = text.split(/\*\*(.+?)\*\*/g)
  return parts.map((part, i) => (i % 2 ? h('strong', part) : part)).filter(p => p !== '')
}

function render() {
  const nodes = blocks.value.map((b) => {
    if (b.kind === 'p') {
      const children: (VNode | string)[] = []
      b.lines.forEach((line, i) => {
        if (i) children.push(h('br'))
        children.push(...inline(line))
      })
      return h('p', children)
    }
    return h(b.kind, b.items.map(item => h('li', inline(item))))
  })
  return h('div', { class: ['rich', { streaming: props.streaming }] }, nodes)
}
</script>

<template>
  <render />
</template>

<style scoped>
.rich {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.rich :deep(p) {
  margin: 0;
}

.rich :deep(ul),
.rich :deep(ol) {
  margin: 0;
  padding-left: 20px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.rich :deep(li::marker) {
  color: var(--muted-2);
}

.rich :deep(strong) {
  font-weight: 600;
  color: var(--text);
}

/* Cursor al final mientras el texto sigue llegando */
.rich.streaming > :deep(:last-child)::after {
  content: '';
  display: inline-block;
  width: 7px;
  height: 1em;
  margin-left: 3px;
  vertical-align: text-bottom;
  background: var(--muted);
  border-radius: 1px;
  animation: cursor 1s steps(2, start) infinite;
}

@keyframes cursor {
  to { visibility: hidden; }
}

@media (prefers-reduced-motion: reduce) {
  .rich.streaming > :deep(:last-child)::after {
    animation: none;
  }
}
</style>
