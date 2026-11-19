<script setup lang="ts">
import type { DateRange } from '~/composables/useChats'

const props = defineProps<{
  title: string
  min?: string
  max?: string
  disabled?: boolean
}>()

const range = defineModel<DateRange>({ required: true })

const emit = defineEmits<{
  submit: []
  cancel: []
}>()

const invalid = computed(() => !range.value.desde || !range.value.hasta || range.value.desde > range.value.hasta)
</script>

<template>
  <form class="date-form" @submit.prevent="!invalid && emit('submit')">
    <span class="title">{{ props.title }}</span>
    <label>
      Desde
      <input v-model="range.desde" type="date" :min="min" :max="max" required>
    </label>
    <label>
      Hasta
      <input v-model="range.hasta" type="date" :min="min" :max="max" required>
    </label>
    <div class="actions">
      <button type="button" class="ghost" @click="emit('cancel')">Cancelar</button>
      <button type="submit" :disabled="invalid || disabled">Consultar</button>
    </div>
    <p v-if="range.desde && range.hasta && range.desde > range.hasta" class="hint">
      La fecha "desde" debe ser anterior a "hasta".
    </p>
  </form>
</template>

<style scoped>
.date-form {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 10px 14px;
  padding: 12px 14px;
  background: var(--panel-sunken);
  border: 1px solid var(--border-2);
  border-radius: 12px;
}

.title {
  width: 100%;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-2);
}

label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--muted);
}

input {
  background: var(--field);
  color: var(--text);
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  padding: 7px 10px;
  font-size: 14px;
  font-family: inherit;
}

input:focus {
  outline: none;
  border-color: var(--border-focus);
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

.hint {
  width: 100%;
  margin: 0;
  font-size: 12px;
  color: var(--danger);
}
</style>
