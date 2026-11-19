<script setup lang="ts">
export type Tag =
  | { label: string, kind: 'endpoint', question: string, endpoint: string }
  | { label: string, kind: 'chat', question: string }
  | { label: string, kind: 'dates' }
  | { label: string, kind: 'compare' }
  | { label: string, kind: 'export' }

defineProps<{
  tags: Tag[]
  busy?: boolean
  // Tags cuyo formulario está abierto (se marcan como activos)
  active?: Tag['kind'][]
  canExport?: boolean
  exporting?: boolean
}>()

const emit = defineEmits<{
  use: [tag: Tag]
}>()

function title(tag: Tag) {
  if (tag.kind === 'dates') return 'Elige un rango de fechas'
  if (tag.kind === 'compare') return 'Compara dos especies, facilities, productores o meses'
  if (tag.kind === 'export') return 'Descarga en Excel la última tabla de este chat'
  return tag.question
}
</script>

<template>
  <div class="tags">
    <button
      v-for="tag in tags"
      :key="tag.label"
      type="button"
      class="tag"
      :class="{ active: active?.includes(tag.kind), excel: tag.kind === 'export' }"
      :disabled="tag.kind === 'export' ? !canExport || exporting : busy"
      :title="tag.kind === 'export' && !canExport ? 'Aún no hay una tabla para exportar en este chat' : title(tag)"
      @click="emit('use', tag)"
    >
      <svg v-if="tag.kind === 'compare'" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M7 4v16M17 4v16M3 8l4-4 4 4M13 16l4 4 4-4" />
      </svg>
      <svg v-if="tag.kind === 'export'" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 4v11M7 10l5 5 5-5M5 20h14" />
      </svg>
      {{ tag.kind === 'export' && exporting ? 'Exportando…' : tag.label }}
    </button>
  </div>
</template>

<style scoped>
.tags {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
}

.tag {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: var(--field);
  color: var(--text-1b);
  border: 1px solid var(--border-strong);
  border-radius: 999px;
  padding: 6px 14px;
  font-size: 13px;
  cursor: pointer;
  transition: border-color var(--dur-1) var(--ease), background var(--dur-1) var(--ease), transform var(--dur-1) var(--ease);
}

.tag:hover:not(:disabled),
.tag.active {
  background: var(--hover);
  border-color: var(--border-focus);
}

.tag:active:not(:disabled) {
  transform: scale(0.97);
}

/* Exportar: verde Excel para distinguirlo de las consultas */
.tag.excel {
  color: #2e9e5b;
  border-color: color-mix(in srgb, #2e9e5b 55%, var(--border-strong));
}

.tag.excel:hover:not(:disabled) {
  background: color-mix(in srgb, #2e9e5b 12%, var(--field));
  border-color: #2e9e5b;
}

.tag:disabled {
  opacity: 0.45;
  cursor: default;
}

@media (max-width: 768px) {
  /* En pantallas chicas los tags se abren desde el botón de listado y se muestran completos */
  .tags {
    justify-content: flex-start;
  }
}
</style>
