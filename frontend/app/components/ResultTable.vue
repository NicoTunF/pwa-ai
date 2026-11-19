<script setup lang="ts">
import type { TableData } from '~/composables/useChats'

const props = defineProps<{
  table: TableData
  loading?: boolean
  exporting?: boolean
  pageSize: number
}>()

const emit = defineEmits<{
  more: []
  export: []
  pdf: []
}>()

const partial = computed(() => props.table.rows.length < props.table.total)
</script>

<template>
  <div class="result">
    <DataTable :columns="table.columns" :rows="table.rows" :measures="table.measures" />
    <div class="foot">
      <span v-if="partial">
        Mostrando <strong>{{ table.rows.length.toLocaleString('es-CL') }}</strong>
        de <strong>{{ table.total.toLocaleString('es-CL') }}</strong> filas
      </span>
      <div class="actions">
        <button v-if="partial && table.page" type="button" :disabled="loading" @click="emit('more')">
          {{ loading ? 'Cargando...' : `Cargar ${pageSize} más` }}
        </button>
        <button
          type="button"
          class="excel"
          :disabled="exporting"
          :title="table.page ? 'Descarga todas las filas en Excel' : 'Descarga esta tabla en Excel'"
          @click="emit('export')"
        >
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 4v11M7 10l5 5 5-5M5 20h14" />
          </svg>
          {{ exporting ? 'Exportando…' : 'Excel' }}
        </button>
        <button
          type="button"
          class="pdf"
          :disabled="exporting"
          title="Descarga esta respuesta como informe PDF"
          @click="emit('pdf')"
        >
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 4v11M7 10l5 5 5-5M5 20h14" />
          </svg>
          PDF
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.result {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
  color: var(--muted);
}

.foot strong {
  color: var(--text);
}

.actions {
  display: flex;
  gap: 8px;
  margin-left: auto;
}

button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  white-space: nowrap;
  gap: 6px;
  background: transparent;
  color: var(--text-1b);
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  padding: 5px 12px;
  font-size: 13px;
  cursor: pointer;
}

button:hover:not(:disabled) {
  border-color: var(--border-focus);
}

button.excel {
  color: #2e9e5b;
  border-color: color-mix(in srgb, #2e9e5b 55%, var(--border-strong));
}

button.pdf {
  color: #c4514d;
  border-color: color-mix(in srgb, #c4514d 55%, var(--border-strong));
}

button.pdf:hover:not(:disabled) {
  background: color-mix(in srgb, #c4514d 12%, transparent);
  border-color: #c4514d;
}

button.excel:hover:not(:disabled) {
  background: color-mix(in srgb, #2e9e5b 12%, transparent);
  border-color: #2e9e5b;
}

button:disabled {
  opacity: 0.5;
  cursor: default;
}

/* Celular: el conteo arriba en su propia línea y los botones abajo, a lo ancho */
@media (max-width: 768px) {
  .foot {
    gap: 8px;
  }

  .foot > span {
    width: 100%;
  }

  .actions {
    width: 100%;
    margin-left: 0;
  }

  .actions button {
    flex: 1;
    padding: 8px 12px;
  }
}
</style>
