// Sesión real: el backend valida rut y contraseña contra sistuniche y deja una cookie
// firmada (HttpOnly, el navegador la envía sola). Aquí solo se guarda el nombre para mostrarlo.

const SESSION_KEY = 'pwa-ai-session'

export interface Session {
  rut: string
  name: string
  // Atiende las solicitudes de los usuarios (ve la bandeja y responde)
  responsable?: boolean
  // Ve el panel de administración (uso, responsables y bloqueos)
  admin?: boolean
  // Además asigna y quita administradores; ningún otro administrador le puede cambiar nada
  superadmin?: boolean
}

const session = ref<Session | null>(null)
const checked = ref(false)

// Latido: mientras hay sesión y la app está a la vista, avisa cada minuto que sigue abierta.
// Con eso el panel de administración sabe quién está en línea aunque no esté preguntando.
let latido: ReturnType<typeof setInterval> | undefined
let latir = () => {}
function alVolver() {
  if (document.visibilityState === 'visible') latir()
}
function vigilarLatido(activo: boolean) {
  if (!import.meta.client) return
  if (latido) clearInterval(latido)
  latido = undefined
  document.removeEventListener('visibilitychange', alVolver)
  if (!activo) return
  latido = setInterval(alVolver, 60_000)
  document.addEventListener('visibilitychange', alVolver)
}

function remember(value: Session | null) {
  session.value = value
  vigilarLatido(!!value)
  try {
    if (value) localStorage.setItem(SESSION_KEY, JSON.stringify(value))
    else localStorage.removeItem(SESSION_KEY)
  } catch {
    // Sin almacenamiento no pasa nada: la cookie sigue mandando
  }
}

export function useAuth() {
  const { public: { apiBase } } = useRuntimeConfig()

  latir = () => {
    // Si falla no pasa nada: es solo un aviso, y una sesión vencida la detecta la próxima consulta
    $fetch('/api/auth/latido', { baseURL: apiBase, method: 'POST' }).catch(() => {})
  }

  // Pregunta al backend si la cookie sigue vigente
  async function init() {
    let cached: Session | null = null
    try {
      const raw = localStorage.getItem(SESSION_KEY)
      cached = raw ? JSON.parse(raw) : null
    } catch {
      cached = null
    }
    try {
      remember(await $fetch<Session>('/api/auth/me', { baseURL: apiBase }))
    } catch (err: any) {
      // 401: no hay sesión. Sin conexión: se deja entrar a ver los chats guardados;
      // cualquier consulta nueva volverá a pedir el ingreso si la sesión venció.
      remember(err?.response ? null : cached)
    }
    checked.value = true
  }

  // Devuelve un mensaje de error, o null si entró
  async function login(rut: string, password: string): Promise<string | null> {
    try {
      const user = await $fetch<Session>('/api/auth/login', {
        baseURL: apiBase,
        method: 'POST',
        body: { rut: rut.trim(), password }
      })
      remember(user)
      return null
    } catch (err: any) {
      if (!err?.response) return 'No pude conectar con el servidor. Revisa tu conexión.'
      const detail = err?.data?.detail
      return typeof detail === 'string' ? detail : 'No se pudo iniciar sesión. Intenta de nuevo.'
    }
  }

  async function logout() {
    try {
      await $fetch('/api/auth/logout', { baseURL: apiBase, method: 'POST' })
    } catch {
      // Aunque falle la red, se sale igual de esta pantalla
    }
    remember(null)
  }

  // El backend respondió 401 a una consulta: la sesión venció
  function expire() {
    remember(null)
  }

  return { session, checked, init, login, logout, expire }
}
