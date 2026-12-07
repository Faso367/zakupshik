import { computed, onScopeDispose, watch } from 'vue'
import { useSession } from './useSession'
import { purchaseError } from './usePurchaseApi'

export function usePurchaseScope(resource: () => string = () => '') {
  const session = useSession()
  const scope = computed(() => {
    const buyer = session.buyer.value
    if (buyer && !session.changing.value) return `${buyer.id}:${session.generation.value}:${resource()}`
  })
  let active = new AbortController()
  watch(scope, () => {
    active.abort()
    active = new AbortController()
  }, { flush: 'sync' })
  onScopeDispose(() => active.abort())

  function capture() {
    const owner = scope.value
    if (!owner) return
    const { signal } = active
    const { generation } = session.captureSession()

    function current() {
      return !signal.aborted && scope.value === owner && session.isCurrent(generation)
    }

    function handleSessionError(error: unknown) {
      if (!current()) return
      const failure = purchaseError(error)
      if (failure?.status === 401) session.expireSession(generation)
      if (failure?.code === 'invalid_csrf') void session.refreshSession().catch(() => undefined)
    }

    return { signal, current, handleSessionError }
  }

  return { scope, capture }
}
