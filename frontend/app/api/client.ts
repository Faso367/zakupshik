import createClient, { type ClientOptions } from 'openapi-fetch'
import type { components, paths } from './generated/schema'

const sessionPath = '/api/session'
const csrfHeader = 'X-CSRF-Token'
const writeMethods = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

type ErrorField = components['schemas']['ErrorField']

export interface ApiError {
  status: number
  code: string
  message: string
  fields: ErrorField[]
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isErrorField(value: unknown): value is ErrorField {
  return isRecord(value) && typeof value.field === 'string' && typeof value.code === 'string'
}

export function readApiError(response: Response, body: unknown): ApiError {
  const error = isRecord(body) && isRecord(body.error) ? body.error : {}
  return {
    status: response.status,
    code: typeof error.code === 'string' ? error.code : 'http_error',
    message: typeof error.message === 'string' ? error.message : 'Запрос не выполнен.',
    fields: Array.isArray(error.fields) ? error.fields.filter(isErrorField) : [],
  }
}

export function createApiClient({ fetch }: { fetch?: ClientOptions['fetch'] } = {}) {
  const origin = globalThis.location?.origin
  const client = createClient<paths>({
    baseUrl: origin,
    mode: 'same-origin',
    credentials: 'same-origin',
    fetch,
  })

  let csrfToken: string | undefined
  let nextSessionRequest = 0
  let appliedSessionRequest = 0
  const sessionRequests = new WeakMap<Request, number>()

  client.use({
    onRequest({ request, schemaPath }) {
      if (origin && new URL(request.url).origin !== origin) {
        throw new TypeError('API requests must use the current origin')
      }
      if (schemaPath === sessionPath) {
        sessionRequests.set(request, ++nextSessionRequest)
      }
      if (writeMethods.has(request.method) && csrfToken && !request.headers.has(csrfHeader)) {
        request.headers.set(csrfHeader, csrfToken)
      }
    },
    async onResponse({ request, response }) {
      const sequence = sessionRequests.get(request)
      if (!response.ok || sequence === undefined || sequence < appliedSessionRequest) return

      const body: unknown = await response.clone().json()
      if (sequence >= appliedSessionRequest && isRecord(body) && typeof body.csrf_token === 'string') {
        csrfToken = body.csrf_token
        appliedSessionRequest = sequence
      }
    },
  })

  return client
}

export const api = createApiClient()
