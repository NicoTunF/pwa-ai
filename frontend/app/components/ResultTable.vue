<script setup lang="ts">
import type { TableData, ChartSpec } from '~/composables/useChats'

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

// Gráfico: el que pidió la pregunta o, si no pidió, el que corresponde a la tabla (botón "Gráfico")
const TIEMPO = ['Fecha', 'Día', 'Dia', 'Semana', 'Mes']
const spec = computed<ChartSpec | null>(() => {
  const { columns, rows, measures = [] } = props.table
  // Una comparación desglosada siempre va en pares (también en respuestas guardadas antes de que existiera)
  if (columns[3] === 'Diferencia' && columns[0] !== 'Métrica' && rows.length) return { tipo: 'pares', medida: columns[1] }
  if (props.table.chart) return props.table.chart
  if (rows.length < 2 || !measures.length) return null
  const medida = measures.includes('Kilos') ? 'Kilos' : measures[0]
  if (columns[0] === 'Métrica') return { tipo: 'comparar', medida: 'Kilos' }
  if (columns[3] === 'Diferencia') return { tipo: 'pares', medida: columns[1] }
  if (props.table.anidada) return { tipo: 'multiples', medida }
  return { tipo: TIEMPO.includes(columns[0]) ? 'linea' : 'barras', medida }
})
const vista = ref<'tabla' | 'grafico'>(props.table.chart ? 'grafico' : 'tabla')
// En vivo, la tabla llega antes que la respuesta definitiva (que trae el pedido de gráfico)
watch(() => props.table.chart, c => { if (c) vista.value = 'grafico' })
</script>

<template>
  <div class="result">
    <!-- Al cambiar de vista, una sale y la otra entra con un fundido -->
    <Transition name="vista" mode="out-in">
      <ResultChart v-if="vista === 'grafico' && spec" :table="table" :spec="spec" />
      <DataTable v-else :columns="table.columns" :rows="table.rows" :measures="table.measures" />
    </Transition>
    <div class="foot">
      <!-- Tabla | Gráfico: las dos vistas de las mismas cifras -->
      <div v-if="spec" class="selector" :class="{ derecha: vista === 'grafico' }" role="group" aria-label="Ver como">
        <!-- Píldora que se desliza detrás de la opción elegida -->
        <span class="indicador" aria-hidden="true" />
        <button type="button" :class="{ activo: vista === 'tabla' }" :aria-pressed="vista === 'tabla'" @click="vista = 'tabla'">
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
            <path d="M3 5h18M3 12h18M3 19h18" />
          </svg>
          Tabla
        </button>
        <button type="button" :class="{ activo: vista === 'grafico' }" :aria-pressed="vista === 'grafico'" @click="vista = 'grafico'">
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
            <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />
          </svg>
          Gráfico
        </button>
      </div>
      <span v-if="partial && vista === 'tabla'" class="conteo">
        Mostrando <strong>{{ table.rows.length.toLocaleString('es-CL') }}</strong>
        de <strong>{{ table.total.toLocaleString('es-CL') }}</strong> filas
      </span>
      <div class="actions">
        <button v-if="partial && table.page && vista === 'tabla'" type="button" :disabled="loading" @click="emit('more')">
          {{ loading ? 'Cargando...' : `Cargar ${pageSize} más` }}
        </button>
        <span class="descargar">Descargar</span>
        <button
          type="button"
          class="archivo excel"
          :disabled="exporting"
          :title="table.page ? 'Descarga todas las filas en Excel' : 'Descarga esta tabla en Excel'"
          @click="emit('export')"
        >
          <!-- Hoja de cálculo -->
          <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <rect x="4" y="3" width="16" height="18" rx="2.5" />
            <path d="M4 9h16M4 15h16M10 3v18" />
          </svg>
          {{ exporting ? 'Exportando…' : 'Excel' }}
        </button>
        <button
          type="button"
          class="archivo pdf"
          :disabled="exporting"
          title="Descarga esta respuesta como informe PDF"
          @click="emit('pdf')"
        >
          <!-- Documento -->
          <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M14 3H7.5A2.5 2.5 0 0 0 5 5.5v13A2.5 2.5 0 0 0 7.5 21h9a2.5 2.5 0 0 0 2.5-2.5V8z" />
            <path d="M14 3v5h5M9 13h6M9 17h4" />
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
  align-items: center;
  gap: 8px;
  margin-left: auto;
}

/* Todos los botones de la barra: mismo alto, sin bordes marcados; el color va solo en el ícono */
button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  white-space: nowrap;
  gap: 7px;
  height: 32px;
  box-sizing: border-box;
  background: transparent;
  color: var(--text-1b);
  border: 1px solid transparent;
  border-radius: 8px;
  padding: 0 12px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, border-color 0.15s, transform 0.12s var(--ease);
}

button:hover:not(:disabled) {
  background: var(--chip-bg);
  color: var(--text);
}

button:disabled {
  opacity: 0.5;
  cursor: default;
}

.descargar {
  font-size: 12px;
  color: var(--muted);
  margin-right: 2px;
}

.archivo {
  border-color: var(--border);
}

.archivo.excel svg {
  color: #2e9e5b;
}

.archivo.pdf svg {
  color: var(--tuniche-rojo, #e32428);
}

/* Selector de vista: dos opciones del mismo ancho; la píldora clara se desliza a la elegida */
.selector {
  position: relative;
  display: inline-grid;
  grid-template-columns: 1fr 1fr;
  padding: 3px;
  background: var(--chip-bg);
  border-radius: 10px;
}

.indicador {
  position: absolute;
  top: 3px;
  bottom: 3px;
  left: 3px;
  width: calc(50% - 3px);
  border-radius: 7px;
  background: var(--bg);
  box-shadow: 0 1px 3px rgb(0 0 0 / 14%), 0 0 0 1px var(--border);
  transition: transform 0.35s var(--ease);
}

.selector.derecha .indicador {
  transform: translateX(100%);
}

.selector button {
  position: relative;
  height: 26px;
  padding: 0 12px;
  border: none;
  border-radius: 7px;
  color: var(--muted);
}

.selector button:hover:not(:disabled),
.selector button:hover:not(.activo) {
  background: transparent;
  color: var(--text);
}

.selector button.activo {
  color: var(--text);
}

.selector button svg {
  opacity: 0.75;
  transition: transform var(--dur-1) var(--ease-pop);
}

.selector button.activo svg {
  transform: scale(1.12);
}

/* Pulsar: el botón se hunde un poco */
button:active:not(:disabled) {
  transform: scale(0.96);
}

.archivo svg {
  transition: transform var(--dur-1) var(--ease-pop);
}

.archivo:hover:not(:disabled) svg {
  transform: translateY(1px) scale(1.1);
}

.conteo {
  animation: mv-aparecer var(--dur-2) var(--ease) both;
}

/* Cambio de vista */
.vista-enter-active {
  transition: opacity 0.3s var(--ease), transform 0.3s var(--ease);
}

.vista-leave-active {
  transition: opacity 0.15s ease, transform 0.15s ease;
}

.vista-enter-from {
  opacity: 0;
  transform: translateY(6px);
}

.vista-leave-to {
  opacity: 0;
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
    height: 38px;
  }

  .descargar {
    display: none;
  }
}
</style>
