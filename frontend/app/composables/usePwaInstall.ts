// Instalación como app (PWA): guarda el aviso del navegador para lanzarlo desde un botón propio

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>
}

const deferred = shallowRef<BeforeInstallPromptEvent | null>(null)
const installed = ref(false)
let listening = false

export function usePwaInstall() {
  function listen() {
    if (listening) return
    listening = true
    installed.value = window.matchMedia('(display-mode: standalone)').matches
    window.addEventListener('beforeinstallprompt', (e) => {
      // Evita el aviso automático del navegador; se muestra el botón "Instalar app"
      e.preventDefault()
      deferred.value = e as BeforeInstallPromptEvent
    })
    window.addEventListener('appinstalled', () => {
      installed.value = true
      deferred.value = null
    })
  }

  async function install() {
    const e = deferred.value
    if (!e) return
    await e.prompt()
    await e.userChoice
    deferred.value = null
  }

  const canInstall = computed(() => !!deferred.value && !installed.value)

  return { listen, install, canInstall, installed }
}
