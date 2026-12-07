import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient, readApiError } from './client'

const guest = { buyer: null, csrf_token: 'a'.repeat(64) }
const signedIn = {
  buyer: { id: '20000000-0000-4000-8000-000000000001', display_name: 'Анна' },
  csrf_token: 'b'.repeat(64),
}

beforeEach(() => {
  vi.stubGlobal('location', { origin: 'http://127.0.0.1:8080' })
})
afterEach(() => vi.unstubAllGlobals())

describe('OpenAPI client', () => {
  it('uses the same origin and rotates the CSRF token on sign-in and sign-out', async () => {
    const fetch = vi.fn<(request: Request) => Promise<Response>>()
      .mockResolvedValueOnce(Response.json(guest))
      .mockResolvedValueOnce(Response.json(signedIn))
      .mockResolvedValueOnce(Response.json({ ...guest, csrf_token: 'c'.repeat(64) }))
      .mockResolvedValueOnce(Response.json({ items: [] }))
    const client = createApiClient({ fetch })

    expect((await client.GET('/api/session')).data).toEqual(guest)
    await client.POST('/api/session', { body: { username: 'anna', password: 'demo' } })
    await client.DELETE('/api/session')
    await client.POST('/api/categories', { body: { name: 'Крупа' } })

    const requests = fetch.mock.calls.map(([request]) => request)
    expect(requests.map(request => request.credentials)).toEqual(Array(4).fill('same-origin'))
    expect(requests.map(request => new URL(request.url).origin)).toEqual(Array(4).fill(location.origin))
    expect(requests.map(request => request.headers.get('X-CSRF-Token')))
      .toEqual([null, 'a'.repeat(64), 'b'.repeat(64), 'c'.repeat(64)])
  })

  it('keeps the HTTP response and parses field errors without replaying writes', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(Response.json({
      error: { code: 'invalid_csrf', message: 'Обновите сеанс.', fields: null },
    }, { status: 403 }))
    const client = createApiClient({ fetch })
    const { error, response } = await client.POST('/api/categories', { body: { name: 'Крупа' } })
    expect(readApiError(response, error)).toEqual({
      status: 403, code: 'invalid_csrf', message: 'Обновите сеанс.', fields: [],
    })
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(readApiError(new Response(null, { status: 422 }), {
      error: { code: 'validation_error', message: 'Проверьте поля.', fields: [{ field: 'name', code: 'required' }] },
    }).fields).toEqual([{ field: 'name', code: 'required' }])
  })

  it('passes caller cancellation through to fetch', async () => {
    const controller = new AbortController()
    const started = Promise.withResolvers<void>()
    const client = createApiClient({
      fetch: request => new Promise((_resolve, reject) => {
        request.signal.addEventListener('abort', () => reject(request.signal.reason), { once: true })
        started.resolve()
      }),
    })
    const result = client.GET('/api/categories', { signal: controller.signal })
    await started.promise
    controller.abort()
    await expect(result).rejects.toMatchObject({ name: 'AbortError' })
  })

  it('keeps the newer token when an older session response finishes late', async () => {
    const pending = Promise.withResolvers<Response>()
    const fetch = vi.fn<(request: Request) => Promise<Response>>()
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(Response.json(signedIn))
      .mockResolvedValueOnce(Response.json(guest))
    const client = createApiClient({ fetch })
    const stale = client.GET('/api/session')
    await client.POST('/api/session', { body: { username: 'anna', password: 'demo' } })
    pending.resolve(Response.json(guest))
    await stale
    await client.DELETE('/api/session')
    expect(fetch.mock.calls[2]?.[0].headers.get('X-CSRF-Token')).toBe(signedIn.csrf_token)
  })
})
