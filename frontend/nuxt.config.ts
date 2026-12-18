// La versión de la app se lleva en package.json y se muestra bajo el logo
import pkg from './package.json'

export default defineNuxtConfig({
  compatibilityDate: '2025-07-15',
  devtools: { enabled: false },
  telemetry: false,
  runtimeConfig: {
    public: {
      // Vacío = el navegador llama a /api en la misma dirección del frontend, y Nuxt lo
      // reenvía al backend (ver routeRules). Así funciona igual desde otro equipo o el celular.
      apiBase: '',
      version: pkg.version
    }
  },
  // Proxy: /api/... del frontend → backend en este mismo PC
  routeRules: {
    '/api/**': { proxy: 'http://localhost:4000/api/**' }
  },
  app: {
    head: {
      title: 'Tuniche · Consulta de fruta',
      htmlAttrs: { lang: 'es' },
      meta: [
        // interactive-widget=resizes-content: al abrir el teclado en el celular, la app se achica
        // al espacio que queda arriba (como una app de chat) en vez de empujar toda la página
        { name: 'viewport', content: 'width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content' },
        { name: 'description', content: 'Consulta la recepción, el proceso, el packing, la existencia y los envases de la fruta en Tuniche, en formato chat.' },
        // PWA: color de la barra del sistema (se actualiza al cambiar de tema) y modo app en iOS
        { name: 'theme-color', content: '#1b1b1f' },
        { name: 'mobile-web-app-capable', content: 'yes' },
        { name: 'apple-mobile-web-app-capable', content: 'yes' },
        { name: 'apple-mobile-web-app-title', content: 'Tuniche' },
        { name: 'apple-mobile-web-app-status-bar-style', content: 'black-translucent' }
      ],
      link: [
        { rel: 'manifest', href: '/manifest.webmanifest' },
        { rel: 'icon', type: 'image/png', href: '/icons/favicon-64.png' },
        { rel: 'apple-touch-icon', href: '/icons/apple-touch-icon.png' }
      ],
      script: [
        {
          // Aplica el tema guardado antes de pintar, para que no parpadee el tema oscuro
          innerHTML: "try{if(localStorage.getItem('pwa-ai-theme')==='light')document.documentElement.dataset.theme='light'}catch(e){}",
          tagPosition: 'head'
        }
      ]
    }
  }
})
