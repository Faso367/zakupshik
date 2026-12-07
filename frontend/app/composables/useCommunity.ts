import { watch } from 'vue'
import { api, readApiError } from '../api/client'
import type { CreateCandidate } from '../utils/communityForms'
import { communityError, communityFieldError, createCommunitySubmission } from '../utils/communityForms'
import { sessionAuthor } from '../utils/sessionState'
import { useSession } from './useSession'

async function reply<T>(request: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
  const { data, error, response } = await request
  if (data === undefined) throw readApiError(response, error)
  return data
}

export function useCommunity() {
  const session = useSession()
  let submitComment = createCommunitySubmission()
  let submitCandidate = createCommunitySubmission()
  watch(session.authorKey, () => {
    submitComment = createCommunitySubmission()
    submitCandidate = createCommunitySubmission()
  }, { flush: 'sync' })

  async function write<T>(
    buyerOnly: boolean,
    local: AbortSignal,
    send: (signal: AbortSignal, author: string, csrfToken: string) => Promise<T>,
  ) {
    const expectedAuthor = session.authorKey.value
    const verified = await session.ensureSession()
    const author = sessionAuthor(verified)
    if ((expectedAuthor !== undefined && expectedAuthor !== author) || session.authorKey.value !== author) {
      throw new DOMException('Автор изменился.', 'AbortError')
    }
    if (buyerOnly && !verified.buyer) {
      throw { status: 401, code: 'buyer_required', message: 'Войдите как закупщик.', fields: [] }
    }
    const current = session.captureSession()
    const signal = AbortSignal.any([local, current.signal])
    signal.throwIfAborted()
    try {
      const result = await send(signal, author, verified.csrf_token)
      signal.throwIfAborted()
      return result
    } catch (failure) {
      signal.throwIfAborted()
      const error = communityError(failure)
      if (buyerOnly && error?.status === 401) session.expireSession(current.generation)
      if (error?.code === 'invalid_csrf') await session.refreshSession().catch(() => undefined)
      throw failure
    }
  }

  return {
    async categories(signal: AbortSignal, q?: string) {
      return (await reply(api.GET('/api/categories', { params: { query: { q } }, signal }))).items
    },
    async territories(signal: AbortSignal) {
      return (await reply(api.GET('/api/territories', { signal }))).items
    },
    getComments(id: string, signal: AbortSignal) {
      return reply(api.GET('/api/suppliers/{id}/comments', { params: { path: { id } }, signal }))
    },
    createCategory(name: string, local: AbortSignal) {
      const normalized = name.trim().replace(/\s+/gu, ' ')
      if (!normalized || normalized.length > 80) {
        throw communityFieldError('name', 'Введите название категории длиной до 80 символов.')
      }
      return write(true, local, (signal, _author, csrfToken) => reply(api.POST('/api/categories', {
        body: { name: normalized }, headers: { 'X-CSRF-Token': csrfToken }, signal,
      })))
    },
    addComment(id: string, draft: string, local: AbortSignal) {
      const text = draft.trim()
      if (!text || text.length > 600) {
        throw communityFieldError('text', 'Введите текст комментария длиной до 600 символов.')
      }
      const body = { text }
      return write(false, local, (signal, author, csrfToken) => submitComment(`${author}:${id}`, body, key =>
        reply(api.POST('/api/suppliers/{id}/comments', {
          params: { path: { id }, header: { 'Idempotency-Key': key, 'X-CSRF-Token': csrfToken } }, body, signal,
        })),
      ))
    },
    createCandidate(body: CreateCandidate, local: AbortSignal) {
      return write(true, local, (signal, author, csrfToken) => submitCandidate(author, body, key =>
        reply(api.POST('/api/candidates', {
          params: { header: { 'Idempotency-Key': key, 'X-CSRF-Token': csrfToken } }, body, signal,
        })),
      ))
    },
  }
}
