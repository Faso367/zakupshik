import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { effectScope, nextTick, ref, type EffectScope } from 'vue'
import { createApiClient } from '../../app/api/client'
import { useRefresh, type RefreshJob, type RefreshSummary } from '../../app/composables/useRefresh'
import { refreshValue } from '../../app/utils/refreshDisplay'
import examples from '../../../contracts/examples/refresh.json'

const supplierA = examples.queued.response.body.supplier_id
const supplierB = '30000000-0000-4000-8000-000000000002'
const jobA = examples.queued.response.body.id
const locationA = `/api/refresh-jobs/${jobA}`

function reply(body: unknown, status = 200, headers?: HeadersInit) {
  return new Response(JSON.stringify(body), { status, headers })
}

function accepted(status: 'queued' | 'running' = 'queued') {
  return reply({ ...examples.queued.response.body, status }, 202, { Location: locationA })
}

const advancePoll = () => vi.advanceTimersByTimeAsync(1500)
const scopes: EffectScope[] = []

function setup(last: RefreshSummary | null = null) {
  const supplierId = ref(supplierA)
  const lastRefresh = ref(last)
  const refreshAvailable = ref(true)
  const fetch = vi.fn<(request: Request) => Promise<Response>>()
  const session = {
    ensureSession: vi.fn(async () => ({ csrf_token: 'original' })),
    refreshSession: vi.fn(async () => ({ csrf_token: 'renewed' })),
    captureSession: () => ({ signal: new AbortController().signal }),
  }
  const completed = vi.fn()
  const scope = effectScope()
  scopes.push(scope)
  const state = scope.run(() => useRefresh({
    supplierId: () => supplierId.value,
    lastRefresh: () => lastRefresh.value,
    refreshAvailable: () => refreshAvailable.value,
    client: createApiClient({ fetch: (input, init) => fetch(new Request(input, init)) }),
    session,
    onCompleted: completed,
  }))!
  return { ...state, supplierId, lastRefresh, refreshAvailable, fetch, completed, scope, session }
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('location', { origin: 'https://goulash.example' })
})

afterEach(() => {
  scopes.splice(0).forEach(scope => scope.stop())
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('Обновление карточки', () => {
  it.each([
    ['succeeded', examples['fully-succeeded'].response.body],
    ['partial', examples.partial.response.body],
    ['failed', examples['full-failure'].response.body],
  ] as const)('останавливает опрос и сообщает итог %s один раз', async (status, result) => {
    const state = setup()
    state.fetch.mockResolvedValueOnce(accepted())
      .mockResolvedValueOnce(reply(examples.running.response.body))
      .mockResolvedValueOnce(reply(result))

    await Promise.all([state.start(), state.start()])
    expect(state.fetch).toHaveBeenCalledTimes(1)
    const post = state.fetch.mock.calls[0]![0]
    expect(new URL(post.url).pathname).toBe(`/api/suppliers/${supplierA}/refresh`)
    expect(post.method).toBe('POST')
    expect(post.credentials).toBe('same-origin')
    expect(post.headers.get('X-CSRF-Token')).toBe('original')
    expect(state.job.value?.status).toBe('queued')
    expect(state.canStart.value).toBe(false)

    await advancePoll()
    expect(state.job.value?.status).toBe('running')
    expect(new URL(state.fetch.mock.calls[1]![0].url).pathname).toBe(locationA)
    await advancePoll()
    expect(state.job.value?.status).toBe(status)
    expect(state.completed).toHaveBeenCalledExactlyOnceWith(result)
    expect(state.canStart.value).toBe(true)

    state.lastRefresh.value = { id: jobA, status, finished_at: result.finished_at }
    await nextTick()
    await vi.advanceTimersByTimeAsync(6000)
    expect(state.fetch).toHaveBeenCalledTimes(3)
  })

  it('продолжает опрос, когда воркер вернул задание в очередь с частичными данными', async () => {
    const state = setup()
    const intermediate = { ...examples.partial.response.body, status: 'queued', finished_at: undefined }
    state.fetch.mockResolvedValueOnce(accepted('running'))
      .mockResolvedValueOnce(reply(intermediate))
      .mockResolvedValueOnce(reply(examples.partial.response.body))
    await state.start()
    await advancePoll()
    expect(state.job.value?.status).toBe('queued')
    expect(state.job.value?.fact_outcomes).toEqual(intermediate.fact_outcomes)
    expect(state.completed).not.toHaveBeenCalled()
    await advancePoll()
    expect(state.completed).toHaveBeenCalledOnce()
  })

  it('после возврата читает последнее активное задание без POST', async () => {
    const state = setup()
    state.fetch.mockResolvedValueOnce(reply(examples.running.response.body))
      .mockResolvedValueOnce(reply(examples.partial.response.body))
    state.lastRefresh.value = { id: jobA, status: 'running', finished_at: null }
    await nextTick()
    await vi.advanceTimersByTimeAsync(0)
    expect(state.job.value?.status).toBe('running')
    await advancePoll()
    expect(state.fetch.mock.calls.map(([request]) => request.method)).toEqual(['GET', 'GET'])
    expect(state.completed).toHaveBeenCalledOnce()
  })

  it('читает сохранённый итог и не инвалидирует данные повторно при открытии', async () => {
    const state = setup()
    const result = examples['full-failure'].response.body
    state.fetch.mockResolvedValueOnce(reply(result))
    state.lastRefresh.value = { id: jobA, status: 'failed', finished_at: result.finished_at }
    await nextTick()
    await vi.advanceTimersByTimeAsync(0)
    expect(state.job.value).toEqual(result)
    expect(state.completed).not.toHaveBeenCalled()
  })

  it.each(['смена карточки', 'уход со страницы'])('игнорирует опоздавший ответ (%s)', async (leave) => {
    const state = setup()
    let deliver!: (value: Response) => void
    state.fetch.mockResolvedValueOnce(accepted())
      .mockImplementationOnce(() => new Promise(resolve => { deliver = resolve }))
    await state.start()
    await advancePoll()
    const inFlight = state.fetch.mock.calls[1]![0]
    if (leave === 'смена карточки') {
      state.supplierId.value = supplierB
      await nextTick()
      expect(state.job.value).toBeUndefined()
    } else {
      state.scope.stop()
    }
    expect(inFlight.signal.aborted).toBe(true)
    deliver(reply(examples.partial.response.body))
    await vi.advanceTimersByTimeAsync(10000)
    expect(state.completed).not.toHaveBeenCalled()
    expect(state.fetch).toHaveBeenCalledTimes(2)
    expect(state.job.value?.status).not.toBe('partial')
  })

  it('отменяет запланированный опрос при размонтировании', async () => {
    const state = setup()
    state.fetch.mockResolvedValueOnce(accepted())
    await state.start()
    state.scope.stop()
    await advancePoll()
    expect(state.fetch).toHaveBeenCalledTimes(1)
  })

  it('при 429 сразу читает Location, оставляя блокировку нового POST', async () => {
    const state = setup()
    const limit = examples['too-soon-after-refresh'].response
    const terminal = examples.partial.response.body
    state.fetch.mockResolvedValueOnce(reply(limit.body, 429, limit.headers))
      .mockResolvedValueOnce(reply(terminal))
    await state.start()
    expect(state.job.value).toEqual(terminal)
    expect(state.completed).toHaveBeenCalledExactlyOnceWith(terminal)
    expect(state.retrySeconds.value).toBe(60)
    await vi.advanceTimersByTimeAsync(59000)
    await state.start()
    expect(state.fetch).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(1000)
    expect(state.canStart.value).toBe(true)
  })

  it.each([
    examples['refresh-initiator-limited'].response,
    examples['refresh-queue-full'].response,
  ])('показывает ожидание по Retry-After без нового запроса ($body.error.code)', async (limit) => {
    const state = setup()
    state.fetch.mockResolvedValueOnce(reply(limit.body, 429, limit.headers))
    await state.start()
    const seconds = Number(limit.headers['Retry-After'])
    expect(state.retrySeconds.value).toBe(seconds)
    expect(state.error.value).toBe(limit.body.error.message)
    await vi.advanceTimersByTimeAsync(seconds * 1000)
    expect(state.canStart.value).toBe(true)
    expect(state.fetch).toHaveBeenCalledTimes(1)
    expect(state.completed).not.toHaveBeenCalled()
  })

  it('после 409 показывает отсутствие источника и блокирует повторную постановку', async () => {
    const state = setup()
    const result = examples['no-registered-source'].response
    state.fetch.mockResolvedValueOnce(reply(result.body, 409))
    await state.start()
    await state.start()
    expect(state.sourceAvailable.value).toBe(false)
    expect(state.error.value).toBe(result.body.error.message)
    expect(state.fetch).toHaveBeenCalledTimes(1)
    expect(state.completed).not.toHaveBeenCalled()
  })

  it('после ошибки CSRF обновляет сеанс при явном повторе', async () => {
    const state = setup()
    state.fetch.mockResolvedValueOnce(reply(examples['refresh-csrf-required'].response.body, 403))
      .mockResolvedValueOnce(accepted())
    await state.start()
    expect(state.error.value).toContain('сеанс')
    expect(state.fetch).toHaveBeenCalledTimes(1)
    expect(state.session.refreshSession).not.toHaveBeenCalled()
    await state.start()
    expect(state.session.refreshSession).toHaveBeenCalledOnce()
    expect(state.fetch.mock.calls[1]![0].headers.get('X-CSRF-Token')).toBe('renewed')
    expect(state.job.value?.status).toBe('queued')
  })

  it('после сетевой ошибки опроса повторяет GET того же задания', async () => {
    const state = setup()
    state.fetch.mockResolvedValueOnce(accepted())
      .mockRejectedValueOnce(new TypeError('offline'))
      .mockResolvedValueOnce(reply(examples.partial.response.body))
    await state.start()
    await advancePoll()
    expect(state.canRetryRead.value).toBe(true)
    expect(state.canStart.value).toBe(false)
    expect(state.completed).not.toHaveBeenCalled()
    await state.retryRead()
    expect(state.fetch.mock.calls.map(([request]) => request.method)).toEqual(['POST', 'GET', 'GET'])
    expect(state.completed).toHaveBeenCalledOnce()
  })

  it('после исчезновения задания разрешает создать новое', async () => {
    const state = setup()
    state.fetch.mockResolvedValueOnce(accepted())
      .mockResolvedValueOnce(reply(examples['missing-job'].response.body, 404))
    await state.start()
    await advancePoll()
    expect(state.job.value).toBeUndefined()
    expect(state.canStart.value).toBe(true)
    expect(state.canRetryRead.value).toBe(false)
    expect(state.completed).not.toHaveBeenCalled()
  })

  it('игнорирует результат чужой компании даже на корректном URL задания', async () => {
    const state = setup()
    const otherResult = { ...examples.partial.response.body, supplier_id: supplierB } as RefreshJob
    state.fetch.mockResolvedValueOnce(accepted()).mockResolvedValueOnce(reply(otherResult))
    await state.start()
    await advancePoll()
    expect(state.job.value?.status).toBe('queued')
    expect(state.canRetryRead.value).toBe(true)
    expect(state.completed).not.toHaveBeenCalled()
  })

  it('сохраняет единицы, точность, валюту и отрицательное значение факта', () => {
    expect(refreshValue({ value: '450', unit: 'kg', value_kg: '450' })).toBe('450 кг')
    expect(refreshValue({ kind: 'from', amount: '64.20', currency: 'RUB', unit: 'kg' })).toBe('от 64,20 ₽/кг')
    expect(refreshValue({ kind: 'money', value: '10000', currency: 'RUB', caveat: 'по городу' })).toBe('10000 ₽, по городу')
    expect(refreshValue({ kind: 'on_request' })).toBe('По запросу')
    expect(refreshValue(false)).toBe('Нет')
    expect(refreshValue(true, 'delivery_coverage')).toBe('Условие опубликовано')
  })
})
