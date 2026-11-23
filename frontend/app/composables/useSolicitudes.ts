// Solicitudes y observaciones a Tuniche, y sus respuestas: lo que el usuario envía y lo que vuelve.
// El estado es uno solo para toda la app: el chat puede abrir el formulario y la barra lateral
// muestra cuántas respuestas hay sin leer.

export interface SolicitudMensaje {
  fecha: string
  lado: 'usuario' | 'tuniche'
  nombre: string
  texto: string
}

export interface SolicitudReferencia {
  pregunta?: string
  titulo?: string
  filtros?: string[]
  resumen?: string
  // El identificador de la pregunta sobre la que se opina: une el feedback con el registro de uso
  ref?: string
}

export interface Solicitud {
  n: number
  creada: string
  actualizada: string
  rut: string
  nombre: string
  tipo: string
  tipo_texto: string
  estado: 'abierta' | 'respondida' | 'cerrada'
  referencia: SolicitudReferencia | null
  nueva_para_usuario: boolean
  nueva_para_tuniche: boolean
  mensajes: SolicitudMensaje[]
}

interface Resumen {
  sin_leer: number
  por_atender: number
  responsable: boolean
  hay_responsables: boolean
}

type Vista = 'mias' | 'bandeja' | 'nueva'

const abierto = ref(false)
const vista = ref<Vista>('mias')
const mias = ref<Solicitud[]>([])
const bandeja = ref<Solicitud[]>([])
const tipos = ref<Record<string, string>>({
  observacion: 'Un dato no me calza',
  solicitud: 'Falta información',
  erronea: 'Información errónea',
  sugerencia: 'Sugerencia',
  otro: 'Otro'
})
const resumen = ref<Resumen>({ sin_leer: 0, por_atender: 0, responsable: false, hay_responsables: true })
const borrador = ref<{ tipo: string, texto: string, referencia: SolicitudReferencia | null }>({ tipo: 'solicitud', texto: '', referencia: null })
const cargando = ref(false)
const enviando = ref(false)
const error = ref('')
const aviso = ref('')

let timer: ReturnType<typeof setInterval> | undefined

export function useSolicitudes() {
  const { public: { apiBase } } = useRuntimeConfig()
  const { expire } = useAuth()
  const api = $fetch.create({
    baseURL: apiBase,
    onResponseError({ response }) {
      if (response.status === 401) expire()
    }
  })

  // Lo que se avisa en la barra lateral: respuestas sin leer y, para quien atiende, solicitudes por atender
  const pendientes = computed(() => resumen.value.sin_leer + resumen.value.por_atender)

  function detalle(err: any, porDefecto: string) {
    const d = err?.data?.detail
    return typeof d === 'string' ? d : (err?.response ? porDefecto : 'No pude conectar con el servidor. Revisa tu conexión.')
  }

  async function refrescarResumen() {
    try {
      resumen.value = await api<Resumen>('/api/solicitudes/resumen')
    } catch {
      // El aviso es un extra: si falla, la app sigue igual
    }
  }

  // Revisa cada minuto si llegó una respuesta (o una solicitud, para quien las atiende)
  function vigilar() {
    detener()
    refrescarResumen()
    timer = setInterval(() => {
      if (document.visibilityState === 'visible') refrescarResumen()
    }, 60_000)
  }

  function detener() {
    if (timer) clearInterval(timer)
    timer = undefined
  }

  async function cargar(cual: Vista = vista.value) {
    cargando.value = true
    error.value = ''
    try {
      if (cual === 'bandeja') {
        const r = await api<{ solicitudes: Solicitud[] } & Resumen>('/api/solicitudes/bandeja')
        bandeja.value = r.solicitudes
        resumen.value = { sin_leer: r.sin_leer, por_atender: r.por_atender, responsable: r.responsable, hay_responsables: r.hay_responsables }
      } else {
        const r = await api<{ solicitudes: Solicitud[], tipos: Record<string, string> } & Resumen>('/api/solicitudes')
        mias.value = r.solicitudes
        tipos.value = r.tipos
        resumen.value = { sin_leer: r.sin_leer, por_atender: r.por_atender, responsable: r.responsable, hay_responsables: r.hay_responsables }
      }
    } catch (err: any) {
      error.value = detalle(err, 'No pude cargar el feedback.')
    } finally {
      cargando.value = false
    }
  }

  function abrir(cual?: Vista) {
    // Quien atiende solicitudes parte en la bandeja si hay algo esperando
    vista.value = cual ?? (resumen.value.responsable && resumen.value.por_atender && !resumen.value.sin_leer ? 'bandeja' : 'mias')
    aviso.value = ''
    abierto.value = true
    if (vista.value !== 'nueva') cargar()
  }

  function cerrarPanel() {
    abierto.value = false
    error.value = ''
  }

  function ver(cual: Vista) {
    vista.value = cual
    error.value = ''
    if (cual !== 'nueva') cargar(cual)
  }

  // Abre el formulario, con lo que ya se sepa: el texto que dictó en el chat o la respuesta que observa
  function nueva(inicial: { tipo?: string, texto?: string, referencia?: SolicitudReferencia | null } = {}) {
    borrador.value = {
      tipo: inicial.tipo ?? (inicial.referencia ? 'observacion' : 'solicitud'),
      texto: inicial.texto ?? '',
      referencia: inicial.referencia ?? null
    }
    vista.value = 'nueva'
    error.value = ''
    aviso.value = ''
    abierto.value = true
  }

  async function enviar() {
    if (enviando.value) return false
    enviando.value = true
    error.value = ''
    try {
      await api('/api/solicitudes', { method: 'POST', body: borrador.value })
      borrador.value = { tipo: 'solicitud', texto: '', referencia: null }
      aviso.value = 'Feedback enviado. La respuesta te llegará aquí.'
      vista.value = 'mias'
      await cargar('mias')
      return true
    } catch (err: any) {
      error.value = detalle(err, 'No pude enviar el feedback.')
      return false
    } finally {
      enviando.value = false
    }
  }

  async function escribir(n: number, texto: string, cerrar = false) {
    if (enviando.value) return false
    enviando.value = true
    error.value = ''
    try {
      await api(`/api/solicitudes/${n}/mensajes`, { method: 'POST', body: { texto, cerrar } })
      await cargar()
      return true
    } catch (err: any) {
      error.value = detalle(err, 'No pude enviar el mensaje.')
      return false
    } finally {
      enviando.value = false
    }
  }

  async function cerrarSolicitud(n: number) {
    error.value = ''
    try {
      await api(`/api/solicitudes/${n}/cerrar`, { method: 'POST' })
      await cargar()
    } catch (err: any) {
      error.value = detalle(err, 'No pude cerrar el feedback.')
    }
  }

  function olvidar() {
    detener()
    abierto.value = false
    mias.value = []
    bandeja.value = []
    resumen.value = { sin_leer: 0, por_atender: 0, responsable: false, hay_responsables: true }
  }

  return {
    abierto, vista, mias, bandeja, tipos, resumen, borrador, cargando, enviando, error, aviso, pendientes,
    vigilar, olvidar, refrescarResumen, abrir, cerrarPanel, ver, nueva, enviar, escribir, cerrarSolicitud
  }
}
