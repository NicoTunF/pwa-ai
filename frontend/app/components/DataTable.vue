<script setup lang="ts">
const props = defineProps<{
  columns: string[]
  rows: (string | number | null)[][]
  // Columnas que son cantidades (kilos, bins...) y llevan separador de miles
  measures?: string[]
}>()

// Filas que aparecen entran en cascada; las que llegan con "Cargar más" empiezan su propia cascada
const desde = ref(0)
watch(() => props.rows.length, (n, antes) => { desde.value = n > antes ? antes : 0 })

// Columnas numéricas: el título se alinea a la derecha igual que los números
const numericCols = computed(() =>
  props.columns.map((_, j) => props.rows.some(r => typeof r[j] === 'number'))
)

function format(value: string | number | null, col: number) {
  if (value === null || value === '') return '—'
  if (typeof value === 'number') {
    if (props.measures?.includes(props.columns[col]!)) return value.toLocaleString('es-CL')
    // Resto de enteros sin separador: muchos son identificadores (Planilla, CodFacilitie...)
    return Number.isInteger(value) ? String(value) : value.toLocaleString('es-CL')
  }
  // Fechas tipo "2025-11-17 00:00:00" → "2025-11-17"
  if (/^\d{4}-\d{2}-\d{2} 00:00:00$/.test(value)) return value.slice(0, 10)
  return value
}
</script>

<template>
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th v-for="(col, j) in columns" :key="col" :class="{ num: numericCols[j] }">{{ col }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(row, i) in rows" :key="i" :style="{ '--i': Math.max(0, i - desde) }">
          <td
            v-for="(value, j) in row"
            :key="j"
            :class="{ num: typeof value === 'number', empty: value === null || value === '' }"
          >
            {{ format(value, j) }}
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.table-wrap {
  max-height: 440px;
  overflow: auto;
  border: 1px solid var(--border);
  border-radius: 10px;
}

table {
  border-collapse: collapse;
  font-size: 13px;
  white-space: nowrap;
}

/* Ocupa todo el ancho cuando cabe; si no, se desplaza hacia el lado */
table {
  /* Ocupa todo el ancho cuando cabe; si no, se desplaza hacia el lado */
  min-width: 100%;
}

th {
  position: sticky;
  top: 0;
  background: var(--hover);
  color: var(--text-2);
  font-weight: 600;
  text-align: left;
  padding: 8px 12px;
  border-bottom: 1px solid var(--border-2);
}

td {
  padding: 6px 12px;
  border-bottom: 1px solid var(--row-line);
  color: var(--text-1b);
}

tbody tr:last-child td {
  border-bottom: none;
}

tbody tr:nth-child(even) td {
  background: var(--row-alt);
}

tbody tr:hover td {
  background: var(--row-hover);
}

tbody tr {
  animation: mv-subir 0.4s var(--ease) both;
  animation-delay: calc(min(var(--i, 0), 14) * 28ms);
}

td {
  transition: background 0.15s;
}

th.num,
td.num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

/* La primera columna identifica la fila: siempre a la izquierda */
th:first-child,
td:first-child {
  text-align: left;
}

td.empty {
  color: var(--text-faint);
}
</style>
