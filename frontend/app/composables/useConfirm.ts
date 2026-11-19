// Diálogo propio de confirmación (reemplaza a window.confirm) y de elección entre opciones
export interface ConfirmOptions {
  title: string
  message?: string
  confirmText?: string
  cancelText?: string
  // Acción destructiva: el botón de confirmar se muestra en rojo
  danger?: boolean
}

export interface Choice {
  value: string
  label: string
  // Texto secundario bajo la opción (p. ej. cuántas filas incluye)
  hint?: string
}

export interface ChooseOptions {
  title: string
  message?: string
  choices: Choice[]
  cancelText?: string
}

interface DialogState {
  title: string
  message?: string
  confirmText?: string
  cancelText?: string
  danger?: boolean
  choices?: Choice[]
  icon?: 'info' | 'danger' | 'download'
  resolve: (value: string | null) => void
}

const state = ref<DialogState | null>(null)

export function useConfirm() {
  function open(s: Omit<DialogState, 'resolve'>) {
    return new Promise<string | null>((resolve) => {
      // Si ya había uno abierto, se da por cancelado
      state.value?.resolve(null)
      state.value = { ...s, resolve }
    })
  }

  // Sí / no: devuelve true si se confirmó
  async function confirm(options: ConfirmOptions) {
    return (await open({ ...options, icon: options.danger ? 'danger' : 'info' })) === 'ok'
  }

  // Varias opciones: devuelve el value elegido, o null si se canceló
  function choose(options: ChooseOptions) {
    return open({ ...options, icon: 'download' })
  }

  function close(value: string | null) {
    state.value?.resolve(value)
    state.value = null
  }

  return { state, confirm, choose, close }
}
