// Registra el service worker (solo en la versión compilada: en desarrollo guardaría
// en caché archivos que cambian a cada rato) y escucha el aviso de instalación.
export default defineNuxtPlugin(() => {
  usePwaInstall().listen()

  if (!('serviceWorker' in navigator)) return

  if (import.meta.dev) {
    // Si quedó uno de una versión compilada en este mismo puerto, se quita para no ver código viejo
    navigator.serviceWorker.getRegistrations().then(regs => regs.forEach(r => r.unregister()))
    return
  }

  const register = () => navigator.serviceWorker.register('/sw.js').catch(() => {
    // Sin service worker la app funciona igual, solo que no abre sin conexión
  })
  // La versión compilada carga tan rápido que "load" puede haber pasado antes de este plugin
  if (document.readyState === 'complete') register()
  else window.addEventListener('load', register, { once: true })
})
