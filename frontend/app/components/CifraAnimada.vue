<script setup lang="ts">
// Muestra una cifra ya formateada ("4.308.131 kg", "62,1 %", "20.054") contando desde 0 hasta su valor.
// Si el texto no es una sola cifra (fechas, códigos de lote, rangos), se muestra tal cual, sin animar.
const props = defineProps<{ valor: string }>()

// prefijo · número en formato chileno (miles con punto, decimales con coma) · sufijo
const CIFRA = /^(\D*?)(-?\d{1,3}(?:\.\d{3})*(?:,\d+)?)(\D*)$/
const DURACION = 900

const texto = ref(props.valor)
let cuadro = 0
let actual = 0

function leer(v: string) {
  const m = CIFRA.exec(v.trim())
  if (!m) return null
  const decimales = m[2]!.split(',')[1]?.length ?? 0
  const numero = Number(m[2]!.replace(/\./g, '').replace(',', '.'))
  return Number.isFinite(numero) ? { antes: m[1]!, numero, decimales, despues: m[3]! } : null
}

function formatear(n: number, decimales: number) {
  const [ent, dec] = Math.abs(n).toFixed(decimales).split('.')
  const miles = ent!.replace(/\B(?=(\d{3})+(?!\d))/g, '.')
  return (n < 0 ? '-' : '') + miles + (dec ? ',' + dec : '')
}

function animar(v: string) {
  cancelAnimationFrame(cuadro)
  const c = leer(v)
  const quieto = typeof window === 'undefined' || window.matchMedia('(prefers-reduced-motion: reduce)').matches
  if (!c || quieto || c.numero === actual) {
    texto.value = v
    actual = c?.numero ?? 0
    return
  }
  const desde = actual
  const inicio = performance.now()
  const paso = (ahora: number) => {
    const t = Math.min(1, (ahora - inicio) / DURACION)
    const e = 1 - Math.pow(1 - t, 3) // frena al llegar
    actual = desde + (c.numero - desde) * e
    texto.value = t < 1 ? c.antes + formatear(actual, c.decimales) + c.despues : v
    if (t < 1) cuadro = requestAnimationFrame(paso)
    else actual = c.numero
  }
  cuadro = requestAnimationFrame(paso)
}

onMounted(() => animar(props.valor))
watch(() => props.valor, animar)
onBeforeUnmount(() => cancelAnimationFrame(cuadro))
</script>

<template>
  <!-- El valor final, invisible, reserva el ancho: lo de al lado no se mueve mientras cuenta -->
  <span class="cifra-animada">
    <span class="final" aria-hidden="true">{{ valor }}</span>
    <span class="visible">{{ texto }}</span>
  </span>
</template>

<style scoped>
.cifra-animada {
  display: inline-grid;
  font-variant-numeric: tabular-nums;
}

.cifra-animada > span {
  grid-area: 1 / 1;
}

.final {
  visibility: hidden;
}
</style>
