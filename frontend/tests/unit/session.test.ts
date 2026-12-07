import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { effectScope } from 'vue'
import fixtures from '../../../contracts/examples/fixtures.json'
import examples from '../../../contracts/examples/selection.json'
import { createApiClient } from '../../app/api/client'
import { createSelectionStore } from '../../app/composables/useSelection'
import { sessionLoginLocation, sessionReturnTo } from '../../app/utils/sessionReturn'
import { createSessionStore, sessionErrorMessage } from '../../app/utils/sessionState'

const guest = { buyer: null, csrf_token: 'a'.repeat(64) }
const anna = { buyer: { id: 'a', display_name: 'Анна' }, csrf_token: 'b'.repeat(64) }
const guestAfterLogout = { buyer: null, csrf_token: 'c'.repeat(64) }
const boris = { buyer: { id: 'b', display_name: 'Борис' }, csrf_token: 'd'.repeat(64) }
const signIn = { username: 'test-buyer', password: 'unit-test-only' }
const csrfFailure = () => Response.json({
  error: { code: 'invalid_csrf', message: 'Не удалось подтвердить сеанс.' },
}, { status: 403 })

function setup() {
  const fetch = vi.fn<(request: Request) => Promise<Response>>()
  const client = createApiClient({ fetch })
  return { client, fetch, session: createSessionStore(client) }
}

function headers(fetch: ReturnType<typeof setup>['fetch']) {
  return fetch.mock.calls.map(([request]) => request.headers.get('X-CSRF-Token'))
}

beforeEach(() => vi.stubGlobal('location', { origin: 'http://127.0.0.1:8080' }))
afterEach(() => vi.unstubAllGlobals())

describe('сеанс закупщика', () => {
  it('U10 — поздний успех Анны не меняет имя, строки, счётчик или отметки Бориса', async () => {
    const { client, fetch, session } = setup()
    const example = examples['put-b-flour'].response.body
    const [groupA, groupB] = example.groups
    const annaGroup = {
      supplier: fixtures.suppliers.a,
      items: [
        { ...groupA!.items[0], offer: fixtures.offers.a_east, product: fixtures.products.a_flour },
        { ...groupA!.items[1], offer: fixtures.offers.a_sugar, product: fixtures.products.a_sugar },
      ],
    }
    const borisGroup = {
      supplier: fixtures.suppliers.b,
      items: [{ ...groupB!.items[0], offer: fixtures.offers.b_flour, product: fixtures.products.b_flour }],
    }
    const annaSelection = { ...example, groups: [annaGroup, borisGroup] }
    const borisSelection = { ...example, total_companies: 1, filtered_companies: 1, groups: [borisGroup] }
    const lateAnnaResponse = Promise.withResolvers<Response>()
    const startedAnnaRead = Promise.withResolvers<Request>()
    fetch
      .mockResolvedValueOnce(Response.json(guest))
      .mockResolvedValueOnce(Response.json(anna))
      .mockResolvedValueOnce(Response.json(annaSelection))
      .mockImplementationOnce(request => {
        startedAnnaRead.resolve(request)
        // This response is delivered even after cancellation to exercise the generation check.
        return lateAnnaResponse.promise
      })
      .mockResolvedValueOnce(Response.json(guestAfterLogout))
      .mockResolvedValueOnce(Response.json(boris))
      .mockResolvedValueOnce(Response.json(borisSelection))

    const scope = effectScope()
    const selection = scope.run(() => createSelectionStore(client, session))!
    try {
      await session.login(signIn)
      await selection.load()
      expect(session.buyer.value?.display_name).toBe('Анна')
      expect(selection.totalCompanies.value).toBe(2)
      expect(selection.isSelected(fixtures.offers.a_east.id)).toBe(true)

      const lateRead = selection.load()
      const request = await startedAnnaRead.promise
      const annaGeneration = session.generation.value
      await session.logout()
      expect(request.signal.aborted).toBe(true)
      expect(session.isCurrent(annaGeneration)).toBe(false)
      expect(session.buyer.value).toBeNull()
      expect(selection.groups.value).toEqual([])
      expect(selection.totalCompanies.value).toBe(0)

      await session.login(signIn)
      await selection.load()
      expect(selection.totalCompanies.value).toBe(1)
      lateAnnaResponse.resolve(Response.json(annaSelection))
      await lateRead
      session.expireSession(annaGeneration)
      expect(session.buyer.value?.display_name).toBe('Борис')
      expect(selection.groups.value.map(group => group.supplier.id)).toEqual([fixtures.suppliers.b.id])
      expect(selection.totalCompanies.value).toBe(1)
      expect(selection.isSelected(fixtures.offers.a_east.id)).toBe(false)
      expect(selection.isSelected(fixtures.offers.b_flour.id)).toBe(true)
      expect(fetch).toHaveBeenCalledTimes(7)
    } finally {
      scope.stop()
    }
  })

  it('при актуальном 401 синхронно убирает покупателя и отменяет запросы', async () => {
    const { fetch, session } = setup()
    fetch.mockResolvedValueOnce(Response.json(anna)).mockResolvedValueOnce(Response.json(guest))
    await session.ensureSession()
    const request = session.captureSession()
    session.expireSession(request.generation)
    expect(session.buyer.value).toBeNull()
    expect(session.csrfToken.value).toBeNull()
    expect(request.signal.aborted).toBe(true)
    await expect(session.ensureSession()).resolves.toEqual(guest)
  })

  it('прячет профиль сразу по сигналу соседней вкладки и отбрасывает запоздалое состояние', async () => {
    const { fetch, session } = setup()
    const sent = Promise.withResolvers<Request>()
    const stale = Promise.withResolvers<Response>()
    fetch.mockResolvedValueOnce(Response.json(anna))
      .mockImplementationOnce(request => {
        sent.resolve(request)
        return stale.promise
      })
      .mockResolvedValueOnce(Response.json(boris))

    await session.ensureSession()
    const first = session.synchronizeSession().catch(error => error)
    expect(session.buyer.value).toBeNull()
    expect(session.changing.value).toBe(true)
    expect(session.authorKey.value).toBe('buyer:a')
    const request = await sent.promise

    const second = session.synchronizeSession()
    expect(request.signal.aborted).toBe(true)
    await expect(session.ensureSession()).resolves.toEqual(boris)
    await second
    stale.resolve(Response.json(guest))
    expect(await first).toMatchObject({ name: 'AbortError' })
    expect(session.buyer.value).toEqual(boris.buyer)
    expect(session.authorKey.value).toBe('buyer:b')
    expect(session.changing.value).toBe(false)
  })

  it.each([anna, guest])('разделяет поколение запроса и подтверждённого автора', async (current) => {
    const { fetch, session } = setup()
    const renewed = { ...current, csrf_token: 'e'.repeat(64) }
    fetch.mockResolvedValueOnce(Response.json(current)).mockResolvedValueOnce(Response.json(renewed))

    await session.ensureSession()
    const author = session.authorKey.value
    const request = session.captureSession()
    await session.refreshSession()
    expect(session.authorKey.value).toBe(author)
    expect(session.csrfToken.value).toBe(renewed.csrf_token)
    expect(request.signal.aborted).toBe(true)
  })

  it('получает гостевой CSRF и использует токены входа и выхода', async () => {
    const { fetch, session } = setup()
    fetch
      .mockResolvedValueOnce(Response.json(guest))
      .mockResolvedValueOnce(Response.json(anna))
      .mockResolvedValueOnce(Response.json(guestAfterLogout))
      .mockResolvedValueOnce(Response.json(boris))
    await Promise.all([session.ensureSession(), session.ensureSession()])
    await session.login(signIn)
    await session.logout()
    await session.login(signIn)
    expect(headers(fetch)).toEqual([null, guest.csrf_token, anna.csrf_token, guestAfterLogout.csrf_token])
    expect(session.csrfToken.value).toBe(boris.csrf_token)
  })

  it('обновляет истёкший CSRF при входе и ждёт повторной отправки', async () => {
    const { fetch, session } = setup()
    fetch
      .mockResolvedValueOnce(Response.json(guest))
      .mockResolvedValueOnce(csrfFailure())
      .mockResolvedValueOnce(Response.json(guestAfterLogout))
      .mockResolvedValueOnce(Response.json(anna))

    await expect(session.login(signIn)).rejects.toMatchObject({ status: 403, code: 'invalid_csrf' })
    expect(session.changing.value).toBe(false)
    expect(session.csrfToken.value).toBe(guestAfterLogout.csrf_token)
    expect(fetch.mock.calls.map(([request]) => request.method)).toEqual(['GET', 'POST', 'GET'])
    await expect(session.login(signIn)).resolves.toEqual(anna)
    expect(headers(fetch)).toEqual([null, guest.csrf_token, null, guestAfterLogout.csrf_token])
  })

  it('при истёкшем выходе очищает покупателя по гостевому ответу', async () => {
    const { fetch, session } = setup()
    fetch
      .mockResolvedValueOnce(Response.json(anna))
      .mockResolvedValueOnce(csrfFailure())
      .mockResolvedValueOnce(Response.json(guest))

    await session.ensureSession()
    const request = session.captureSession()
    await expect(session.logout()).rejects.toMatchObject({ code: 'invalid_csrf' })
    expect(session.buyer.value).toBeNull()
    expect(request.signal.aborted).toBe(true)
  })

  it('после ошибки перечитывания CSRF начинает следующий вход со свежего GET', async () => {
    const { fetch, session } = setup()
    fetch
      .mockResolvedValueOnce(Response.json(guest))
      .mockResolvedValueOnce(csrfFailure())
      .mockRejectedValueOnce(new TypeError('Network error'))
      .mockResolvedValueOnce(Response.json(guestAfterLogout))
      .mockResolvedValueOnce(Response.json(boris))

    await expect(session.login(signIn)).rejects.toMatchObject({ code: 'invalid_csrf' })
    expect(session.csrfToken.value).toBeNull()
    await expect(session.login(signIn)).resolves.toEqual(boris)
    expect(headers(fetch)).toEqual([null, guest.csrf_token, null, null, guestAfterLogout.csrf_token])
  })

  it('блокирует параллельный вход и оставляет повтор доступным после ошибки пароля', async () => {
    const { fetch, session } = setup()
    const failedLogin = Promise.withResolvers<Response>()
    fetch
      .mockResolvedValueOnce(Response.json(guest))
      .mockReturnValueOnce(failedLogin.promise)
      .mockResolvedValueOnce(Response.json(anna))

    const first = session.login(signIn)
    await expect(session.login(signIn)).rejects.toMatchObject({ code: 'session_busy' })
    failedLogin.resolve(Response.json({ error: {
      message: 'Неверные учётные данные.', code: 'invalid_credentials',
    } }, { status: 401 }))
    await expect(first).rejects.toMatchObject({ status: 401, code: 'invalid_credentials' })
    expect(sessionErrorMessage({ status: 401, code: 'invalid_credentials' }, '')).toContain('логин или пароль')
    expect(session.changing.value).toBe(false)
    await expect(session.login(signIn)).resolves.toEqual(anna)
    expect(fetch.mock.calls.map(([request]) => request.method)).toEqual(['GET', 'POST', 'POST'])
  })
})

describe('возврат после входа', () => {
  it('сохраняет фильтр и якорь внутреннего маршрута', () => {
    const returnTo = '/selection?category_id=flour&has_comments=true#offer-east'
    expect(sessionLoginLocation(returnTo)).toEqual({ path: '/login', query: { returnTo } })
    expect(sessionReturnTo(returnTo)).toBe(returnTo)
  })

  it.each([
    'https://other.invalid', '//other.invalid', '/\\other.invalid', '/%2fother.invalid',
    '/.//other.invalid', '/items/../login', '/%6cogin?returnTo=%2F', '/api/session',
    '/%00anything', undefined, ['/selection', '/'],
  ])('направляет недопустимое значение %s к поиску', (value) => {
    expect(sessionReturnTo(value)).toBe('/')
  })
})
