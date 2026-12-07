import { useNuxtApp, useRouter } from '#app'
import { api } from '../api/client'
import { sessionLoginLocation } from '../utils/sessionReturn'
import { createSessionStore } from '../utils/sessionState'

const stores = new WeakMap<ReturnType<typeof useNuxtApp>, ReturnType<typeof createSessionStore>>()

export function useSession() {
  const app = useNuxtApp()
  const router = useRouter()
  let session = stores.get(app)
  if (!session) {
    const channel = import.meta.client && typeof BroadcastChannel === 'function'
      ? new BroadcastChannel('goulash:session')
      : undefined
    const shared = createSessionStore(api, () => channel?.postMessage('changed'))
    channel?.addEventListener('message', ({ data }) => {
      if (data === 'changed') void shared.synchronizeSession().catch(() => undefined)
    })
    if (channel) app.vueApp.onUnmount(() => channel.close())
    session = shared
    stores.set(app, session)
  }
  const store = session

  async function requireBuyer(returnTo: string): Promise<boolean> {
    await store.ensureSession()
    if (store.isAuthenticated.value) return true

    await router.push(sessionLoginLocation(returnTo))
    return false
  }

  return { ...store, requireBuyer }
}
