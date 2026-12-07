import { ref } from 'vue'
import { describe, expect, it } from 'vitest'
import type { PurchaseCalculation, PurchaseOrder } from '../../app/composables/usePurchaseApi'
import { usePurchaseCalculation } from '../../app/composables/usePurchaseCalculation'
import { estimateAmount, estimateCost, estimateInputAmount, estimatePrice } from '../../app/composables/usePurchaseEstimateDisplay'

const draft: PurchaseOrder = {
  id: 'my-order', revision: 1, status: 'draft', items: [], item_count: 0,
  destination: { territory_code: null, address: null }, needed_by: null,
  created_at: '2026-12-05T00:00:00Z', updated_at: '2026-12-05T00:00:00Z',
}
const result: PurchaseCalculation = {
  id: 'calc', order_id: draft.id, revision: 1, calculated_at: draft.created_at, search_complete: true,
  states_visited: 0, best_variant_id: null, variants: [], uncovered_items: [], item_issues: [], unmatched_quote_target_ids: [],
}

describe('Срок жизни сметы', () => {
  it('применяет ответ только для последнего запроса своего заказа и ревизии', () => {
    const order = ref<PurchaseOrder>(draft)
    const state = usePurchaseCalculation(() => order.value)
    const old = state.begin(draft, () => true)
    const current = state.begin(draft, () => true)
    expect(old.apply(result)).toBe(false)
    expect(current.apply({ ...result, order_id: 'other-order' })).toBe(false)
    expect(current.apply({ ...result, revision: 2 })).toBe(false)
    expect(current.apply(result)).toBe(true)
    expect(state.calculation.value).toBe(result)
    order.value = { ...draft, revision: 2 }
    expect(current.apply(result)).toBe(false)
  })

  it('после очистки или смены сеанса не принимает запоздалый результат', async () => {
    let currentSession = true
    const state = usePurchaseCalculation(() => draft)
    const request = state.begin(draft, () => currentSession)
    const reply = Promise.withResolvers<PurchaseCalculation>()
    const applied = reply.promise.then(request.apply)
    state.clear()
    reply.resolve(result)
    expect(await applied).toBe(false)
    const anotherRequest = state.begin(draft, () => currentSession)
    currentSession = false
    expect(anotherRequest.apply(result)).toBe(false)
    expect(state.calculation.value).toBeUndefined()
  })
})

it('показывает ноль, оценку, границы и цену по запросу отдельно', () => {
  const cost = { amount: null, lower: null, upper: null, estimate: null, currency: 'RUB' } as const
  expect(estimateCost({ ...cost, amount: '0' }, 'Уточняется')).toBe('0\u00a0₽')
  expect(estimateCost({ ...cost, estimate: '60.123456' }, 'Уточняется')).toBe('≈ 60,123456\u00a0₽')
  expect(estimateCost({ ...cost, lower: '50', upper: '66.2' }, 'Уточняется')).toBe('50–66,2\u00a0₽')
  expect(estimateCost(cost, 'Уточняется')).toBe('Уточняется')
  expect(estimatePrice({ kind: 'on_request', amount: null, amount_to: null, currency: null, unit: null,
    basis: 'catalog', vat: 'unknown', vat_rate: null, evidence: null, observed_on: null }, 'Уточняется')).toBe('По запросу')
  expect(estimateAmount('999999999999.000001', 'RUB')).toBe('999\u00a0999\u00a0999\u00a0999,000001\u00a0₽')
  expect(estimateInputAmount(' 0,00 ')).toBe('0.00')
  expect(estimateInputAmount('1e3')).toBeUndefined()
})
