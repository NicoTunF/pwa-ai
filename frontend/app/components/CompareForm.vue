<script setup lang="ts">
import type { CompareDraft } from '~/composables/useChats'

const form = defineModel<CompareDraft>({ required: true })

defineProps<{
  // Valores conocidos para autocompletar (especies, facilities, meses...)
  options: string[]
  disabled?: boolean
}>()

const emit = defineEmits<{
  submit: []
  cancel: []
}>()

const groups = [
  { value: '', label: 'Sin desglose' },
  { value: 'facility', label: 'Por facility' },
  { value: 'productor', label: 'Por productor' },
  { value: 'especie', label: 'Por especie' },
  { value: 'variedad', label: 'Por variedad' },
  { value: 'dia', label: 'Por día' }
]

const valid = computed(() => !!form.value.a.trim() && !!form.value.b.trim())
const listId = `compare-options-${Math.random().toString(36).slice(2, 8)}`
</script>

<template>
  <form class="compare-form" @submit.prevent="valid && emit('submit')">
    <span class="title">Comparar</span>
    <div class="row">
      <label>
        Primero
        <input v-model="form.a" :list="listId" placeholder="Ej: cerezas" autocomplete="off">
      </label>
      <span class="vs">vs</span>
      <label>
        Segundo
        <input v-model="form.b" :list="listId" placeholder="Ej: ciruelas" autocomplete="off">
      </label>
      <label class="group">
        Desglose
        <select v-model="form.por">
          <option v-for="g in groups" :key="g.value" :value="g.value">{{ g.label }}</option>
        </select>
      </label>
    </div>
    <datalist :id="listId">
      <option v-for="o in options" :key="o" :value="o" />
    </datalist>
    <div class="foot">
      <span class="hint">Puedes comparar especies, facilities, productores, variedades o meses.</span>
      <div class="actions">
        <button type="button" class="ghost" @click="emit('cancel')">Cancelar</button>
        <button type="submit" :disabled="!valid || disabled">Comparar</button>
      </div>
    </div>
  </form>
</template>

<style scoped>
.compare-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px;
  background: var(--panel-sunken);
  border: 1px solid var(--border-2);
  border-radius: 14px;
}

.title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-2);
}

.row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 10px;
}

label {
  flex: 1 1 150px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--muted);
}

label.group {
  flex: 0 1 150px;
}

.vs {
  padding-bottom: 9px;
  font-size: 12px;
  font-weight: 600;
  color: var(--muted-2);
  text-transform: uppercase;
}

input,
select {
  width: 100%;
  box-sizing: border-box;
  background: var(--field);
  color: var(--text);
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  padding: 7px 10px;
  font-size: 14px;
  font-family: inherit;
}

input:focus,
select:focus {
  outline: none;
  border-color: var(--border-focus);
}

.foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.hint {
  font-size: 12px;
  color: var(--muted-2);
}

.actions {
  display: flex;
  gap: 8px;
  margin-left: auto;
}

button {
  background: var(--accent);
  color: var(--accent-text);
  border: none;
  border-radius: 8px;
  padding: 8px 14px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

button.ghost {
  background: transparent;
  color: var(--text-2);
  border: 1px solid var(--border-strong);
  font-weight: 500;
}

button:disabled {
  opacity: 0.45;
  cursor: default;
}
</style>
