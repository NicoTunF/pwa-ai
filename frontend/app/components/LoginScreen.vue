<script setup lang="ts">
defineProps<{
  theme: 'dark' | 'light'
}>()

const emit = defineEmits<{
  toggleTheme: []
}>()

const { login } = useAuth()

const username = ref('')
const password = ref('')
const showPassword = ref(false)
const error = ref<string | null>(null)
const sending = ref(false)
const shake = ref(false)
const userInput = ref<HTMLInputElement>()

onMounted(() => userInput.value?.focus())

// RUT: solo números y K, con el guion antes del dígito verificador puesto automáticamente.
// Sirve igual si se escribe, se pega con puntos o lo completa el navegador.
function formatRut(raw: string) {
  const clean = raw.replace(/[^0-9kK]/g, '').toUpperCase().slice(0, 9)
  if (clean.length < 2) return clean.replace('K', '')
  // La K solo puede ser el dígito verificador
  return `${clean.slice(0, -1).replace(/K/g, '')}-${clean.slice(-1)}`
}

function onRutInput(event: Event) {
  const el = event.target as HTMLInputElement
  username.value = formatRut(el.value)
  // Vue no reescribe el campo si el valor formateado no cambió (p. ej. al teclear una letra)
  if (el.value !== username.value) el.value = username.value
}

// Vista de la tarjeta: ingreso o recuperar contraseña
const view = ref<'login' | 'forgot'>('login')
const backBtn = ref<HTMLButtonElement>()

function openForgot() {
  error.value = null
  view.value = 'forgot'
  setTimeout(() => backBtn.value?.focus(), 250)
}

function closeForgot() {
  view.value = 'login'
  setTimeout(() => userInput.value?.focus(), 250)
}

async function submit() {
  if (sending.value) return
  sending.value = true
  error.value = await login(username.value, password.value)
  sending.value = false
  if (error.value) {
    // Pequeña sacudida de la tarjeta para marcar el error
    shake.value = false
    nextTick(() => (shake.value = true))
    password.value = ''
  }
}

// El mensaje de error se borra en cuanto el usuario vuelve a escribir
watch([username, password], () => {
  if (error.value && password.value) error.value = null
})
</script>

<template>
  <main class="login">
    <Transition name="swap" mode="out-in">
    <!-- Recuperar contraseña: por ahora no hay envío automático, se indica a quién pedirla -->
    <div v-if="view === 'forgot'" key="forgot" class="card">
      <div class="logos" role="img" aria-label="Tuniche">
        <img class="logo" :class="{ visible: theme === 'dark' }" src="/logo-dark.png" alt="">
        <img class="logo" :class="{ visible: theme === 'light' }" src="/logo-light.png" alt="">
      </div>

      <div class="head">
        <h1>¿Olvidaste tu contraseña?</h1>
        <p>Te ayudamos a recuperar el acceso.</p>
      </div>

      <div class="notice">
        <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="12" cy="12" r="9" />
          <path d="M12 11v5M12 8h.01" />
        </svg>
        <p>
          Tu contraseña es la misma de sistuniche. Para restablecerla, escríbele al área de Informática
          de Tuniche indicando tu RUT{{ username.trim() ? ` (${username.trim()})` : '' }} y te entregarán una nueva.
        </p>
      </div>

      <button ref="backBtn" type="button" class="submit" @click="closeForgot">Volver al ingreso</button>
    </div>

    <form v-else key="login" class="card" :class="{ shake }" novalidate @submit.prevent="submit" @animationend="shake = false">
      <div class="logos" role="img" aria-label="Tuniche">
        <img class="logo" :class="{ visible: theme === 'dark' }" src="/logo-dark.png" alt="">
        <img class="logo" :class="{ visible: theme === 'light' }" src="/logo-light.png" alt="">
      </div>

      <div class="head">
        <h1>Consulta de fruta</h1>
        <p>Recepción, proceso, packing, existencia y envases. Ingresa con tu RUT.</p>
      </div>

      <label>
        RUT
        <input
          ref="userInput"
          :value="username"
          type="text"
          autocomplete="username"
          autocapitalize="characters"
          spellcheck="false"
          placeholder="12345678-9"
          maxlength="10"
          @input="onRutInput"
          :aria-invalid="!!error"
        >
      </label>

      <label>
        Contraseña
        <span class="password">
          <input
            v-model="password"
            :type="showPassword ? 'text' : 'password'"
            autocomplete="current-password"
            placeholder="Tu contraseña"
            :aria-invalid="!!error"
          >
          <button
            type="button"
            class="eye"
            :title="showPassword ? 'Ocultar contraseña' : 'Mostrar contraseña'"
            :aria-label="showPassword ? 'Ocultar contraseña' : 'Mostrar contraseña'"
            @click="showPassword = !showPassword"
          >
            <svg v-if="!showPassword" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z" />
              <circle cx="12" cy="12" r="3" />
            </svg>
            <svg v-else viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M3 3l18 18M10.6 10.6a3 3 0 0 0 4.2 4.2M9.9 5.2A10.4 10.4 0 0 1 12 5c6.5 0 10 7 10 7a17.6 17.6 0 0 1-3.2 4.2M6.6 6.6C3.9 8.3 2 12 2 12s3.5 7 10 7a9.7 9.7 0 0 0 5.4-1.6" />
            </svg>
          </button>
        </span>
      </label>

      <div class="forgot-row">
        <button type="button" class="link" @click="openForgot">¿Olvidaste tu contraseña?</button>
      </div>

      <Transition name="error">
        <p v-if="error" class="error" role="alert">{{ error }}</p>
      </Transition>

      <button type="submit" class="submit" :disabled="!username.trim() || !password || sending">
        {{ sending ? 'Ingresando…' : 'Ingresar' }}
      </button>
    </form>
    </Transition>

    <button type="button" class="theme" @click="emit('toggleTheme')">
      {{ theme === 'dark' ? 'Tema claro' : 'Tema oscuro' }}
    </button>
  </main>
</template>

<style scoped>
.login {
  min-height: 100dvh;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 16px;
  padding: 24px 16px;
  box-sizing: border-box;
  background: var(--bg);
}

.card {
  width: 100%;
  max-width: 380px;
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 28px 26px 24px;
  box-sizing: border-box;
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 18px;
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.25);
  animation: card-in var(--dur-3) var(--ease) both;
}

.card.shake {
  animation: shake 0.5s var(--ease-io);
}

.logos {
  display: grid;
  justify-content: center;
  margin-bottom: 4px;
}

.logo {
  grid-area: 1 / 1;
  height: 72px;
  width: auto;
  opacity: 0;
}

.logo.visible {
  opacity: 1;
}

.head {
  text-align: center;
}

h1 {
  margin: 0;
  font-size: 20px;
  font-weight: 600;
  color: var(--text);
}

.head p {
  margin: 4px 0 0;
  font-size: 14px;
  color: var(--muted);
}

label {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
  color: var(--text-2);
}

input {
  width: 100%;
  box-sizing: border-box;
  padding: 11px 14px;
  background: var(--field);
  color: var(--text);
  border: 1px solid var(--border-strong);
  border-radius: 11px;
  font: inherit;
  font-size: 15px;
  transition: border-color var(--dur-1) var(--ease), box-shadow var(--dur-1) var(--ease);
}

input::placeholder {
  color: var(--muted-2);
}

input:focus {
  outline: none;
  border-color: var(--border-focus);
  box-shadow: 0 0 0 3px var(--glow-3);
}

input[aria-invalid="true"] {
  border-color: var(--danger-border);
}

.password {
  position: relative;
  display: block;
}

.password input {
  padding-right: 44px;
}

.eye {
  position: absolute;
  top: 50%;
  right: 6px;
  transform: translateY(-50%);
  display: flex;
  padding: 6px;
  background: transparent;
  color: var(--muted);
  border: none;
  border-radius: 8px;
  cursor: pointer;
}

.eye:hover {
  color: var(--text);
  background: var(--hover);
}

.error {
  margin: -4px 0 0;
  padding: 9px 12px;
  font-size: 13px;
  color: var(--danger);
  background: var(--danger-bg);
  border: 1px solid var(--danger-border);
  border-radius: 10px;
}

.submit {
  margin-top: 4px;
  padding: 12px;
  background: var(--accent);
  color: var(--accent-text);
  border: none;
  border-radius: 11px;
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
  transition: opacity var(--dur-1) var(--ease), transform var(--dur-1) var(--ease), box-shadow var(--dur-1) var(--ease);
}

.submit:hover:not(:disabled) {
  transform: translateY(-1px);
  box-shadow: 0 8px 20px rgb(0 0 0 / 18%);
}

.submit:active:not(:disabled) {
  transform: scale(0.98);
  box-shadow: none;
}

/* Las partes de la tarjeta entran una tras otra: logo, título, campos, botón */
.card > * {
  animation: mv-subir var(--dur-2) var(--ease) both;
}

.card > :nth-child(2) { animation-delay: 80ms; }
.card > :nth-child(3) { animation-delay: 140ms; }
.card > :nth-child(4) { animation-delay: 200ms; }
.card > :nth-child(5) { animation-delay: 260ms; }
.card > :nth-child(n + 6) { animation-delay: 320ms; }

.submit:disabled {
  opacity: 0.45;
  cursor: default;
}

.theme {
  background: transparent;
  color: var(--muted);
  border: none;
  font-size: 13px;
  cursor: pointer;
}

.theme:hover {
  color: var(--text);
}

.forgot-row {
  display: flex;
  justify-content: flex-end;
  margin-top: -8px;
}

.link {
  padding: 2px 0;
  background: none;
  border: none;
  color: var(--muted);
  font: inherit;
  font-size: 13px;
  text-decoration: underline;
  text-underline-offset: 3px;
  text-decoration-color: transparent;
  cursor: pointer;
  transition: color var(--dur-1) var(--ease), text-decoration-color var(--dur-1) var(--ease);
}

.link:hover,
.link:focus-visible {
  color: var(--text);
  text-decoration-color: currentColor;
  outline: none;
}

.notice {
  display: flex;
  gap: 10px;
  padding: 12px 14px;
  background: var(--panel-2);
  border: 1px solid var(--border);
  border-radius: 12px;
  color: var(--muted);
}

.notice svg {
  flex-shrink: 0;
  margin-top: 1px;
}

.notice p {
  margin: 0;
  font-size: 14px;
  line-height: 1.5;
  color: var(--text-2);
}

/* Cambio entre ingreso y recuperar contraseña */
.swap-enter-active,
.swap-leave-active {
  transition: opacity var(--dur-2) var(--ease), transform var(--dur-2) var(--ease);
}

/* Las salidas son más cortas que las entradas: el cambio se siente ágil */
.swap-leave-active,
.error-leave-active {
  transition-duration: var(--dur-1);
}

.swap-enter-from {
  opacity: 0;
  transform: translateX(12px);
}

.swap-leave-to {
  opacity: 0;
  transform: translateX(-12px);
}

.error-enter-active,
.error-leave-active {
  transition: opacity var(--dur-2) var(--ease), transform var(--dur-2) var(--ease);
}

.error-enter-from,
.error-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

@keyframes card-in {
  from { opacity: 0; transform: translateY(10px) scale(0.98); }
  to { opacity: 1; transform: none; }
}

@keyframes shake {
  0%, 100% { transform: translateX(0); }
  20%, 60% { transform: translateX(-6px); }
  40%, 80% { transform: translateX(6px); }
}

@media (prefers-reduced-motion: reduce) {
  .card,
  .card.shake {
    animation: none;
  }
}
</style>
