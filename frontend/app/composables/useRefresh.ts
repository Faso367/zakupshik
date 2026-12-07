import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { api, readApiError } from '../api/client'
import type { components } from '../api/generated/schema'

type Schema = components['schemas']
type TerminalStatus = Extract<Schema['JobState'], 'succeeded' | 'partial' | 'failed'>
export type RefreshJob = Schema['RefreshJobResponse']
export type RefreshSummary = Schema['LastRefresh']
export type CompletedRefresh = RefreshJob & { status: TerminalStatus }

interface RefreshOptions {
  supplierId: () => string
  refreshAvailable: () => boolean
  lastRefresh: () => RefreshSummary | null | undefined
  session: {
    ensureSession: () => Promise<{ csrf_token: string }>
    refreshSession: () => Promise<{ csrf_token: string }>
    captureSession: () => { signal: AbortSignal }
  }
  onCompleted: (job: CompletedRefresh) => void
  client?: typeof api
}

const pollInterval = 1500
const jobLocation = /^\/api\/refresh-jobs\/([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})$/

function isTerminal(status: RefreshJob['status']): status is TerminalStatus {
  return status === 'succeeded' || status === 'partial' || status === 'failed'
}

function retryDelay(header: string | null) {
  if (!header) return 0
  if (/^\d+$/.test(header)) return Number(header) * 1000
  const date = Date.parse(header)
  return Number.isNaN(date) ? 0 : Math.max(0, date - Date.now())
}

export function useRefresh(options: RefreshOptions) {
  const client = options.client ?? api
  const job = shallowRef<RefreshJob>()
  const phase = ref<'idle' | 'starting' | 'reading'>('idle')
  const error = ref('')
  const retrySeconds = ref(0)
  const missingSource = ref(false)
  const pendingReadId = ref<string>()
  const announced = new Set<string>()
  let observedId: string | undefined
  let abort: AbortController | undefined
  let pollTimer: ReturnType<typeof setTimeout> | undefined
  let retryTimer: ReturnType<typeof setTimeout> | undefined
  let csrfRejected = false

  const busy = computed(() => phase.value !== 'idle')
  const sourceAvailable = computed(() => options.refreshAvailable() && !missingSource.value)
  const canStart = computed(() => sourceAvailable.value && !busy.value
    && !pendingReadId.value && !retrySeconds.value)
  const canRetryRead = computed(() => !busy.value && Boolean(pendingReadId.value))

  function cancel() {
    abort?.abort()
    clearTimeout(pollTimer)
    phase.value = 'idle'
  }

  function resetSupplier() {
    cancel()
    clearTimeout(retryTimer)
    retrySeconds.value = 0
    announced.clear()
    observedId = undefined
    pendingReadId.value = undefined
    job.value = undefined
    error.value = ''
    missingSource.value = false
  }

  function setRetryAfter(header: string | null) {
    clearTimeout(retryTimer)
    const until = Date.now() + retryDelay(header)
    function tick() {
      const remaining = Math.max(0, until - Date.now())
      retrySeconds.value = Math.ceil(remaining / 1000)
      if (remaining > 0) retryTimer = setTimeout(tick, Math.min(remaining, 1000))
    }
    tick()
  }

  function showResult(result: RefreshJob, signal: AbortSignal) {
    job.value = result
    const { id, status } = result
    if (!isTerminal(status)) {
      pollTimer = setTimeout(() => void poll(id, signal), pollInterval)
      return
    }
    pendingReadId.value = undefined
    phase.value = 'idle'
    if (!announced.has(id)) {
      announced.add(id)
      options.onCompleted({ ...result, status })
    }
  }

  async function poll(id: string, signal: AbortSignal) {
    const supplierId = options.supplierId()
    try {
      const { data, error: body, response } = await client.GET('/api/refresh-jobs/{job_id}', {
        params: { path: { job_id: id } }, signal,
      })
      if (signal.aborted || supplierId !== options.supplierId()) return
      if (data?.id === id && data.supplier_id === supplierId) {
        showResult(data, signal)
        return
      }
      if (response.status === 404) {
        pendingReadId.value = undefined
        job.value = undefined
      }
      error.value = response.ok ? 'Получен результат другой проверки.' : readApiError(response, body).message
    } catch {
      if (signal.aborted || supplierId !== options.supplierId()) return
      error.value = 'Не удалось прочитать состояние проверки.'
    }
    phase.value = 'idle'
  }

  function read(id: string, signal: AbortSignal) {
    observedId = id
    pendingReadId.value = id
    phase.value = 'reading'
    return poll(id, signal)
  }

  async function start() {
    if (!canStart.value) return
    const supplierId = options.supplierId()
    phase.value = 'starting'
    error.value = ''
    abort = new AbortController()
    const { signal } = abort
    try {
      const session = await (csrfRejected ? options.session.refreshSession() : options.session.ensureSession())
      if (signal.aborted || supplierId !== options.supplierId()) return
      csrfRejected = false
      const postSignal = AbortSignal.any([signal, options.session.captureSession().signal])
      const { data, error: body, response } = await client.POST('/api/suppliers/{id}/refresh', {
        params: { path: { id: supplierId } },
        headers: { 'X-CSRF-Token': session.csrf_token },
        signal: postSignal,
      })
      if (signal.aborted || supplierId !== options.supplierId()) return
      postSignal.throwIfAborted()
      const id = jobLocation.exec(response.headers.get('Location') ?? '')?.[1]
      if (response.status === 202 && id && data?.id === id && data.supplier_id === supplierId) {
        observedId = id
        pendingReadId.value = id
        phase.value = 'reading'
        showResult(data, signal)
        return
      }
      const failure = readApiError(response, body)
      if (failure.status === 429) {
        setRetryAfter(response.headers.get('Retry-After'))
        if (id) {
          if (job.value?.id !== id) job.value = undefined
          await read(id, signal)
          return
        }
      }
      if (failure.status === 409 && failure.code === 'source_not_registered') missingSource.value = true
      csrfRejected = failure.status === 403 && failure.code === 'invalid_csrf'
      error.value = response.ok ? 'Сервер не вернул адрес проверки.' : failure.message
    } catch {
      if (signal.aborted || supplierId !== options.supplierId()) return
      error.value = 'Не удалось запустить проверку. Попробуйте ещё раз.'
    }
    phase.value = 'idle'
  }

  function retryRead() {
    const id = pendingReadId.value
    if (!id || !canRetryRead.value) return
    error.value = ''
    abort = new AbortController()
    return read(id, abort.signal)
  }

  watch([options.supplierId, () => options.lastRefresh()?.id], ([supplierId, id], previous) => {
    if (supplierId !== previous?.[0]) resetSupplier()
    if (!id || observedId === id || phase.value === 'starting') return
    const summary = options.lastRefresh()
    if (!summary) return
    cancel()
    if (isTerminal(summary.status)) announced.add(id)
    job.value = { ...summary, supplier_id: supplierId, sources: [], fact_outcomes: [] }
    error.value = ''
    abort = new AbortController()
    void read(id, abort.signal)
  }, { immediate: true })

  watch(options.refreshAvailable, (available) => {
    if (available) missingSource.value = false
  })

  onScopeDispose(() => {
    cancel()
    clearTimeout(retryTimer)
  })

  return { job, phase, busy, error, sourceAvailable, retrySeconds, canStart, canRetryRead, start, retryRead }
}
