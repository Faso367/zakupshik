import { computed, shallowRef } from 'vue'
import { readApiError, type ApiError, type createApiClient } from '../api/client'
import type { components } from '../api/generated/schema'

export type SessionResponse = components['schemas']['SessionResponse']
export type SignIn = components['schemas']['SignIn']

type SessionResult = { data?: SessionResponse; error?: unknown; response: Response }

export function sessionAuthor(session: SessionResponse): string {
  return session.buyer ? `buyer:${session.buyer.id}` : 'guest'
}

function sessionData({ data, error, response }: SessionResult): SessionResponse {
  if (data) return data
  throw readApiError(response, error)
}

function hasSessionError(error: unknown, status: number, code: string) {
  return typeof error === 'object' && error !== null && 'status' in error && 'code' in error
    && error.status === status && error.code === code
}

export function sessionErrorMessage(error: unknown, fallback: string): string {
  if (hasSessionError(error, 403, 'invalid_csrf')) {
    return 'Не удалось подтвердить сеанс. Повторите попытку.'
  }
  if (hasSessionError(error, 401, 'invalid_credentials')) {
    return 'Неверный логин или пароль.'
  }
  if (hasSessionError(error, 429, 'login_rate_limited')) {
    return 'Слишком много попыток входа. Попробуйте позже.'
  }
  if (hasSessionError(error, 422, 'validation_error')) {
    return 'Проверьте логин и пароль.'
  }
  return fallback
}

export function createSessionStore(client: ReturnType<typeof createApiClient>, notifyChange?: () => void) {
  const state = shallowRef({
    session: null as SessionResponse | null,
    authorKey: undefined as string | undefined,
    generation: 0,
    controller: new AbortController(),
  })
  const synchronizing = shallowRef(false)
  const mutating = shallowRef(false)
  const buyer = computed(() => synchronizing.value ? null : state.value.session?.buyer ?? null)
  const isAuthenticated = computed(() => buyer.value !== null)
  const csrfToken = computed(() => synchronizing.value ? null : state.value.session?.csrf_token ?? null)
  // Keep the last confirmed author while revalidating. CSRF rotation alone does not change it.
  const authorKey = computed(() => state.value.authorKey)
  const generation = computed(() => state.value.generation)
  const changing = computed(() => mutating.value || synchronizing.value)
  let reading: { generation: number; promise: Promise<SessionResponse> } | undefined
  let mutation: Promise<SessionResponse> | undefined
  let synchronization: Promise<SessionResponse> | undefined

  function setSession(session: SessionResponse | null, rotate = false) {
    const previous = state.value
    if (!rotate && previous.session?.csrf_token === session?.csrf_token
      && previous.session?.buyer?.id === session?.buyer?.id) {
      state.value = { ...previous, session }
      return
    }

    // Publish the new identity and generation together before notifying aborted callers.
    state.value = {
      session,
      authorKey: session ? sessionAuthor(session) : previous.authorKey,
      generation: previous.generation + 1,
      controller: new AbortController(),
    }
    previous.controller.abort()
  }

  function captureSession() {
    const current = state.value
    return { generation: current.generation, signal: current.controller.signal }
  }

  function isCurrent(expectedGeneration: number) {
    return state.value.generation === expectedGeneration
  }

  function expireSession(expectedGeneration: number) {
    if (isCurrent(expectedGeneration)) setSession(null, true)
  }

  function readSession(): Promise<SessionResponse> {
    const current = captureSession()
    if (reading?.generation === current.generation) return reading.promise

    const promise = client.GET('/api/session', { signal: current.signal })
      .then(result => {
        current.signal.throwIfAborted()
        const session = sessionData(result)
        setSession(session)
        return session
      })
      .finally(() => {
        if (reading?.promise === promise) reading = undefined
      })
    reading = { generation: current.generation, promise }
    return promise
  }

  function ensureSession(): Promise<SessionResponse> {
    if (synchronization) return synchronization
    if (mutation) return mutation
    const session = state.value.session
    return session ? Promise.resolve(session) : readSession()
  }

  function refreshSession(): Promise<SessionResponse> {
    return synchronization ?? mutation ?? readSession()
  }

  function synchronizeSession(): Promise<SessionResponse> {
    // Let a local login or logout finish before reading the shared cookie.
    const pending = Promise.resolve(mutation).catch(() => undefined)
      .then(() => readSession())
      .finally(() => {
        if (synchronization === pending) {
          synchronization = undefined
          synchronizing.value = false
        }
      })
    synchronization = pending
    synchronizing.value = true
    setSession(null, true)
    return pending
  }

  async function changeSession(write: (csrfToken: string) => Promise<SessionResult>) {
    if (mutation) {
      throw { status: 0, code: 'session_busy', message: 'Подождите завершения запроса.', fields: [] } satisfies ApiError
    }

    const pending = (async () => {
      // Wait for any read already in flight so it cannot change the cookie after the write.
      const current = await (synchronization ?? reading?.promise ?? state.value.session ?? readSession())
      try {
        const session = sessionData(await write(current.csrf_token))
        setSession(session, true)
        notifyChange?.()
        return session
      } catch (error) {
        if (hasSessionError(error, 403, 'invalid_csrf')) {
          const previousGeneration = generation.value
          try {
            await readSession()
          } catch {
            expireSession(previousGeneration)
          }
        }
        throw error
      }
    })()
    mutation = pending
    mutating.value = true
    try {
      return await pending
    } finally {
      mutation = undefined
      mutating.value = false
    }
  }

  function login(credentials: SignIn) {
    return changeSession(token => client.POST('/api/session', {
      body: credentials,
      headers: { 'X-CSRF-Token': token },
    }))
  }

  function logout() {
    return changeSession(token => client.DELETE('/api/session', {
      headers: { 'X-CSRF-Token': token },
    }))
  }

  return {
    buyer,
    isAuthenticated,
    csrfToken,
    authorKey,
    generation,
    changing,
    ensureSession,
    refreshSession,
    synchronizeSession,
    captureSession,
    isCurrent,
    expireSession,
    login,
    logout,
  }
}
