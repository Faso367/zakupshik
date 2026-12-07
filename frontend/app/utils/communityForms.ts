import type { ApiError } from '../api/client'
import type { components } from '../api/generated/schema'

export type CategoryResponse = components['schemas']['CategoryResponse']
export type TerritoryResponse = components['schemas']['TerritoryResponse']
export type CreateCandidate = components['schemas']['CreateCandidate']
export type CandidateDelivery = components['schemas']['DeliveryInput']

export function communityError(error: unknown): ApiError | undefined {
  if (typeof error !== 'object' || error === null || !('status' in error) || !('code' in error)
    || !('message' in error) || !('fields' in error)) return
  const { status, code, message, fields } = error
  if (typeof status === 'number' && typeof code === 'string' && typeof message === 'string'
    && Array.isArray(fields)) return { status, code, message, fields }
}

export function communityErrorMessage(error: unknown, fallback: string) {
  const failure = communityError(error)
  if (failure?.code === 'invalid_csrf') return 'Не удалось подтвердить сеанс. Повторите попытку.'
  if (failure?.status === 429) return 'Слишком много попыток. Попробуйте позже.'
  return failure?.message ?? fallback
}

export function communityFields(formId: string, error: unknown, aliases: Readonly<Record<string, string>> = {}) {
  const failure = communityError(error)
  function fieldId(field: string) {
    return `${formId}-${field}`
  }
  function message(field: string) {
    const invalid = failure?.fields.some(entry => (aliases[entry.field] ?? entry.field) === field)
    return invalid ? failure?.message : undefined
  }
  return {
    message,
    labelId: (field: string) => `${fieldId(field)}-label`,
    errorId: (field: string) => `${fieldId(field)}-error`,
    attributes: (field: string, explicitLabel = false) => ({
      id: fieldId(field),
      ...(explicitLabel ? { 'aria-labelledby': `${fieldId(field)}-label` } : {}),
      'aria-invalid': message(field) ? ('true' as const) : undefined,
      'aria-describedby': message(field) ? `${fieldId(field)}-error` : undefined,
    }),
  }
}

export function communityFieldError(field: string, message: string): ApiError {
  return { status: 422, code: 'validation_error', message, fields: [{ field, code: 'validation_error' }] }
}

export function communityCategoryKey(value: string) {
  return value.normalize('NFKC').trim().replace(/\s+/gu, ' ').toLowerCase()
}

export function candidateSourceUrl(value: string) {
  if (!value) return undefined
  let url: URL
  try {
    url = new URL(value)
  } catch {
    throw communityFieldError('source_url', 'Введите ссылку на публичную страницу с http:// или https://.')
  }
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
    throw communityFieldError('source_url', 'Введите ссылку на публичную страницу с http:// или https://.')
  }
  return url.href
}

export function candidateBody(form: FormData): CreateCandidate {
  const field = (name: string) => String(form.get(name) ?? '').trim()
  const name = field('name')
  const categoryId = field('category_id')
  if (!name) throw communityFieldError('name', 'Введите название поставщика.')
  if (!categoryId) throw communityFieldError('category_id', 'Выберите категорию товара.')

  const contactValue = field('contact')
  let contact: CreateCandidate['contact']
  if (contactValue) {
    const email = /^[^\s@?&#]+@[^\s@?&#]+$/u.test(contactValue)
    const phone = /^[+\d\s().-]+$/u.test(contactValue) && contactValue.replace(/\D/g, '').length >= 10
    contact = { kind: email ? 'email' : phone ? 'phone' : 'text', value: contactValue }
  }

  const source = candidateSourceUrl(field('source_url'))
  const territory = field('territory_codes')
  const method = field('method')
  const dispatch = field('dispatch_location')
  const tariff = field('tariff_text')
  const leadTime = field('lead_time')
  const schedule = field('schedule')
  const free = field('free_value')
  const unit = field('free_unit')
  const qualification = field('qualification')
  const pickup = field('pickup_available')
  const pickupInfo = field('pickup_info')
  const delivery: CandidateDelivery = {}
  if (territory) delivery.territory_codes = [territory]
  if (method === 'supplier' || method === 'carrier') delivery.method = method
  if (dispatch) delivery.dispatch_location = dispatch
  if (tariff) delivery.tariff_text = tariff
  if (leadTime) delivery.lead_time = { text: leadTime }
  if (schedule) delivery.schedule = schedule
  if (free) {
    if (!Number.isFinite(Number(free)) || Number(free) < 0) {
      throw communityFieldError('free_value', 'Введите неотрицательный порог бесплатной доставки.')
    }
    if (unit !== 'RUB' && unit !== 'kg' && unit !== 't') {
      throw communityFieldError('free_unit', 'Выберите единицу порога.')
    }
    delivery.free_delivery_from = { value: free, unit, qualification: qualification || undefined }
  }
  if (pickup === 'yes' || pickup === 'no') delivery.pickup_available = pickup === 'yes'
  if (pickup === 'yes' && pickupInfo) delivery.pickup_info = pickupInfo

  return {
    name,
    category_id: categoryId,
    ...(contact ? { contact } : {}),
    ...(source ? { source_url: source } : {}),
    ...(Object.keys(delivery).length ? { delivery } : {}),
  }
}

export function createCommunitySubmission(newKey = () => globalThis.crypto.randomUUID()) {
  let attempt: { fingerprint: string; key: string } | undefined

  async function send<T>(scope: string, body: unknown, write: (key: string) => Promise<T>): Promise<T> {
    const fingerprint = JSON.stringify([scope, body])
    if (attempt?.fingerprint !== fingerprint) attempt = { fingerprint, key: newKey() }
    const current = attempt
    try {
      const result = await write(current.key)
      if (attempt === current) attempt = undefined
      return result
    } catch (error) {
      if (attempt === current && communityError(error)?.code === 'idempotency_key_conflict') attempt = undefined
      throw error
    }
  }
  return send
}
