import { describe, expect, it } from 'vitest'
import type { LocationQuery } from 'vue-router'
import { countFilters, readFilters, replaceFilterQuery, selectionApiQuery, toggleQuickDelivery } from '../../app/utils/filters'
import { catalogAssessment, catalogPrice } from '../../app/utils/catalogDisplay'

describe('URL-фильтры каталога и подборки', () => {
  it('передаёт деньги, единицу минимальной партии и false без потери значения', () => {
    const query: LocationQuery = {
      category_id: 'flour', max_minimum: '1.50', minimum_unit: 't', max_price: '64.20',
      max_free_delivery: '0', price_known: 'true', has_comments: 'false',
      delivery: 'confirmed', documents: 'linked', work_area_code: 'sverdlovsk-oblast',
      contact_status: 'in_contact', territory_code: 'ekaterinburg', quantity: '500', quantity_unit: 'kg',
    }
    const model = readFilters(query, 'selection')
    expect(model).toMatchObject({
      category_id: 'flour', max_minimum: '1.50', minimum_unit: 't', max_price: '64.20', price_known: true,
      max_free_delivery: '0', has_comments: false, delivery: 'confirmed', documents: 'linked',
      work_area_code: 'sverdlovsk-oblast', contact_status: 'in_contact',
    })
    expect(replaceFilterQuery(query, model, 'selection')).toEqual(query)
    expect(selectionApiQuery(query)).toMatchObject({
      ...model, territory_code: 'ekaterinburg', quantity: '500', quantity_unit: 'kg',
    })
  })

  it('сброс сохраняет закупочный контекст и категорию каталога', () => {
    const context = { territory_code: 'ekaterinburg', quantity: '500', quantity_unit: 'kg' }
    const query = { ...context, category_id: 'flour', price_known: 'false', has_comments: 'false' }
    expect(replaceFilterQuery(query, {}, 'catalog')).toEqual({ ...context, category_id: 'flour' })
    expect(replaceFilterQuery(query, {}, 'selection')).toEqual(context)
    expect(query).toHaveProperty('price_known', 'false')
  })

  it('переключает быструю доставку и оставляет другие группы фильтров', () => {
    const draft = readFilters({ confirmed_delivery: 'true', max_free_delivery: '9000', has_comments: 'false' }, 'catalog')
    expect(draft.delivery).toBe('confirmed')
    const pickup = toggleQuickDelivery(draft, 'pickup')
    expect(pickup).toMatchObject({ delivery: 'pickup', max_free_delivery: undefined, has_comments: false })
    expect(countFilters(pickup)).toBe(2)
    expect(toggleQuickDelivery(pickup, 'pickup').delivery).toBeUndefined()
  })

  it('применяет только полные пары и известные значения', () => {
    const query = selectionApiQuery({
      max_minimum: '-2', minimum_unit: 't', max_price: ['12', '14'], delivery: 'other',
      quantity: '500', contact_status: 'bogus', has_comments: '0',
    })
    expect(query.has_comments).toBe(false)
    expect(query.max_minimum).toBeUndefined()
    expect(query.minimum_unit).toBeUndefined()
    expect(query.max_price).toBeUndefined()
    expect(query.delivery).toBeUndefined()
    expect(query.quantity).toBeUndefined()
    expect(query.contact_status).toBeUndefined()
  })
})

describe('Цена предложения', () => {
  it('отличает запрос цены, пропуск и цену без единицы', () => {
    expect(catalogPrice({ kind: 'on_request' })).toBe('По запросу')
    expect(catalogPrice({ kind: 'unknown' })).toBe('Цена не указана')
    expect(catalogPrice({ kind: 'unknown', text: '1500 рублей за рейс' })).toBe('1500 рублей за рейс')
    expect(catalogPrice({ kind: 'fixed', amount: 25, currency: 'RUB' })).toBe('25 ₽')
    expect(catalogPrice({ kind: 'range', amount: 25, amount_to: 30, currency: 'RUB', unit: 'kg' })).toBe('25–30 ₽/кг')
  })
})

it('показывает оценку предложения при запросе объёма или территории', () => {
  expect(catalogAssessment({ result: 'eligible', delivery: 'not_requested', minimum: 'not_requested' })).toBe('')
  expect(catalogAssessment({ result: 'clarify', delivery: 'confirmed', minimum: 'unknown' }))
    .toContain('Минимальную партию нужно уточнить')
  expect(catalogAssessment({ result: 'eligible', delivery: 'confirmed', minimum: 'matches' })).toBe('Подходит')
})
