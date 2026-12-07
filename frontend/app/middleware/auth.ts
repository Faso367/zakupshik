import { createError, defineNuxtRouteMiddleware, navigateTo } from '#app'
import { useSession } from '../composables/useSession'
import { sessionLoginLocation } from '../utils/sessionReturn'

export default defineNuxtRouteMiddleware(async (to) => {
  const session = useSession()
  try {
    await session.ensureSession()
  } catch {
    throw createError({ statusCode: 503, message: 'Не удалось проверить сеанс. Повторите попытку.' })
  }
  if (!session.isAuthenticated.value) {
    return navigateTo(sessionLoginLocation(to.fullPath))
  }
})
