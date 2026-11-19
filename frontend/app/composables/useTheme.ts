export type Theme = 'dark' | 'light'

// Misma clave que el script de nuxt.config.ts que aplica el tema antes de pintar la página
export const THEME_KEY = 'pwa-ai-theme'

const theme = ref<Theme>('dark')

// Lo que se usa del objeto que devuelve document.startViewTransition
interface ViewTransitionLike {
  ready: Promise<void>
  updateCallbackDone: Promise<void>
  finished: Promise<void>
  skipTransition: () => void
}

let current: ViewTransitionLike | null = null

export function useTheme() {
  function apply(value: Theme, animate = false) {
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    // Un solo fundido de toda la pantalla (View Transitions): rápido aunque haya tablas
    // con miles de celdas. Navegadores sin soporte cambian de tema al instante.
    if (animate && !reduceMotion && 'startViewTransition' in document) {
      // Si había un fundido en curso (clics seguidos), se termina de inmediato
      current?.skipTransition()
      let applied = false
      const transition = (document as Document & { startViewTransition: (cb: () => void) => ViewTransitionLike })
        .startViewTransition(() => {
          applied = true
          set(value)
        })
      current = transition
      // Un fundido interrumpido rechaza estas promesas: no es un error, solo se omite la animación
      const ignore = () => {}
      transition.ready.catch(ignore)
      transition.updateCallbackDone.catch(ignore)
      transition.finished.catch(ignore).finally(() => {
        if (current === transition) current = null
      })
      // Respaldo: si el navegador no llega a dibujar (pestaña en segundo plano), el tema cambia igual
      setTimeout(() => !applied && set(value), 150)
      return
    }
    set(value)
  }

  function set(value: Theme) {
    const root = document.documentElement
    theme.value = value
    root.dataset.theme = value
    // Barra del sistema de la app instalada con el mismo color de fondo del tema
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', value === 'dark' ? '#1b1b1f' : '#ffffff')
    try {
      localStorage.setItem(THEME_KEY, value)
    } catch {
      // Sin almacenamiento: el tema dura solo esta sesión
    }
  }

  function init() {
    let saved: string | null = null
    try {
      saved = localStorage.getItem(THEME_KEY)
    } catch {
      saved = null
    }
    apply(saved === 'light' ? 'light' : 'dark')
  }

  function toggle() {
    apply(theme.value === 'dark' ? 'light' : 'dark', true)
  }

  return { theme, init, toggle }
}
