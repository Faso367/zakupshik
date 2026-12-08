export default defineNuxtConfig({
  css: ['~/assets/route.css'],
  ssr: false,
  pages: true,
  compatibilityDate: '2026-12-04',
  typescript: { strict: true },
  app: {
    head: {
      htmlAttrs: { lang: 'ru' },
      title: 'Маршрут закупок',
    },
  },
})
