import { catalogUnit } from './catalogDisplay'

export const refreshStatusLabels = {
  queued: 'Проверка в очереди.',
  running: 'Проверяем источники…',
  succeeded: 'Проверка завершена.',
  partial: 'Часть источников не удалось проверить. У этих условий сохранены прежние даты подтверждения.',
  failed: 'Не удалось проверить источники. Прежние подтверждённые сведения сохранены.',
}

export const refreshFactStatuses = {
  confirmed: 'Подтверждено',
  changed: 'Изменилось',
  stale: 'Не удалось подтвердить повторно',
  withdrawn: 'Больше не указано в источнике',
  disputed: 'Источники расходятся',
}

export const refreshFactLabels: Record<string, string> = {
  product_listing: 'Предложение',
  product_identity: 'Товар',
  wholesale: 'Оптовая продажа',
  minimum_order: 'Минимальная партия',
  package_weight: 'Масса упаковки',
  price: 'Цена',
  documents: 'Документы',
  delivery_coverage: 'Зона доставки',
  delivery_tariff: 'Стоимость доставки',
  free_delivery_threshold: 'Порог бесплатной доставки',
  delivery_lead_time: 'Срок доставки',
  delivery_schedule: 'График доставки',
  pickup_address: 'Адрес самовывоза',
  pickup_minimum: 'Минимум для самовывоза',
  office_address: 'Адрес офиса',
}

const sourceErrors: Record<string, string> = {
  source_unavailable: 'Источник недоступен',
  network_error: 'Ошибка соединения с источником',
  http_status: 'Страница недоступна',
  timeout: 'Источник не ответил вовремя',
  parse_error: 'Не удалось прочитать данные страницы',
  tls_error: 'Ошибка защищённого соединения',
  robots_unavailable: 'Недоступны правила доступа к источнику',
  rate_limited: 'Источник ограничил частоту запросов',
}

export function refreshSourceError(code: string) {
  return sourceErrors[code] ?? `Ошибка проверки (${code})`
}

const dateTime = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short' })

export function refreshDate(value: string) {
  return dateTime.format(new Date(value))
}

const valueLabels: Record<string, string> = {
  days: 'дни',
  frequency: 'частота',
  windows: 'окна',
  order_cutoff: 'приём заказов до',
  day_basis: 'тип дней',
  starts_at: 'отсчёт от',
  ends_at: 'до',
  text: 'условие',
  url: 'ссылка',
}

function isAmount(value: unknown): value is string | number {
  return typeof value === 'string' || typeof value === 'number'
}

function decimal(value: string | number) {
  return String(value).replace('.', ',')
}

function unit(value: unknown) {
  if (typeof value !== 'string') return ''
  return value === 'RUB' ? '₽' : catalogUnit(value)
}

export function refreshValue(value: unknown, factKind?: string): string {
  if (value == null) return 'Уточнить'
  if (factKind === 'delivery_coverage' && typeof value === 'boolean') {
    return value ? 'Условие опубликовано' : 'Зона не подтверждена'
  }
  if (typeof value === 'boolean') return value ? 'Да' : 'Нет'
  if (typeof value === 'string') return value
  if (typeof value === 'number') return decimal(value)
  if (Array.isArray(value)) return value.map(item => refreshValue(item)).join(', ')
  if (typeof value !== 'object') return String(value)

  const fields = value as Record<string, unknown>
  const { amount, amount_to, currency, kind, value: quantity, caveat, minimum, maximum, text } = fields
  if (kind === 'unknown') return 'Уточнить'
  if (kind === 'on_request') return 'По запросу'
  if (kind === 'claimed') return typeof text === 'string' ? `Заявлено · ${text}` : 'Документ заявлен'
  if (kind === 'linked' && typeof fields.url === 'string') return fields.url
  if (isAmount(amount)) {
    const prefix = kind === 'from' ? 'от ' : kind === 'estimate' ? '≈ ' : ''
    const range = isAmount(amount_to) ? `–${decimal(amount_to)}` : ''
    const perUnit = fields.unit ? `/${unit(fields.unit)}` : ''
    return `${prefix}${decimal(amount)}${range} ${unit(currency)}${perUnit}`.trim()
  }
  if (isAmount(quantity)) {
    const suffix = typeof caveat === 'string' ? `, ${caveat}` : ''
    return `${decimal(quantity)} ${unit(currency ?? fields.unit)}`.trim() + suffix
  }
  if (isAmount(minimum) && typeof fields.unit === 'string') {
    const range = isAmount(maximum) && maximum !== minimum ? `–${decimal(maximum)}` : ''
    return [
      `${decimal(minimum)}${range} ${unit(fields.unit)}`,
      describeFields(fields, ['minimum', 'maximum', 'unit']),
    ].filter(Boolean).join(' · ')
  }
  return describeFields(fields) || 'Уточнить'
}

function describeFields(fields: Record<string, unknown>, omit: string[] = []) {
  return Object.entries(fields)
    .filter(([key, value]) => value != null && !omit.includes(key))
    .map(([key, value]) => `${valueLabels[key] ?? key} · ${refreshValue(value)}`)
    .join(' · ')
}
