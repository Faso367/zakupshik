import { effectScope, ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { purchaseQuantity, usePurchaseDraft } from '../../app/composables/usePurchaseDraft'
import { usePurchaseSuggestions, type PurchaseSuggestion } from '../../app/composables/usePurchaseSuggestions'

describe('Форма закупки', () => {
  it('сохраняет десятичную точность и проверяет целочисленные единицы', () => {
    expect(purchaseQuantity(' 000100,250 ')).toEqual({ value: '100.25' })
    expect(purchaseQuantity('999999999999,000001')).toEqual({ value: '999999999999.000001' })
    expect(purchaseQuantity('12,0', 0)).toEqual({ value: '12' })
    expect(purchaseQuantity('1,5', 0)).toHaveProperty('error', 'Для этой единицы нужно целое количество.')
    expect(purchaseQuantity('1,125', 2)).toHaveProperty('error', 'Допустимо не более 2 знаков после запятой.')
    for (const invalid of ['', '0', '0,00', '-2', '1e3', '1,2.3', '1000000000000', '0,0000001']) {
      expect(purchaseQuantity(invalid)).toHaveProperty('error')
    }
  })

  it('оставляет соседние позиции при удалении и сбрасывает все поля при смене сеанса', () => {
    const { draft, addItem, removeItem, replace, clear } = usePurchaseDraft()
    replace({ address: '', territoryCode: '', neededBy: '' }, [])
    const first = draft.value.items[0]!
    const sugar = addItem()
    const eggs = addItem()
    draft.value.items[2]!.productText = 'Яйца'
    draft.value.items[2]!.quantity = '500'
    draft.value.items[2]!.unitText = 'шт.'
    draft.value.address = 'Адрес Анны'
    draft.value.territoryCode = 'ekaterinburg'
    draft.value.neededBy = '2026-12-10'
    removeItem(sugar)
    expect(draft.value.items).toMatchObject([
      { key: first.key, productText: '' },
      { key: eggs, productText: 'Яйца', quantity: '500', unitText: 'шт.' },
    ])
    clear()
    expect(draft.value).toMatchObject({
      address: '', territoryCode: '', neededBy: '', items: [],
    })
  })
})

describe('Справочники закупки', () => {
  it('отменяет предыдущий поиск, игнорирует запоздалый результат и отменяет поиск при закрытии поля', async () => {
    vi.useFakeTimers()
    const scope = effectScope()
    try {
      const query = ref<string>()
      const stale = Promise.withResolvers<readonly PurchaseSuggestion<string>[]>()
      const pending = Promise.withResolvers<readonly PurchaseSuggestion<string>[]>()
      const flour: PurchaseSuggestion<string> = { key: 'category:flour', label: 'Мука', value: 'flour' }
      const search = vi.fn<(query: string, signal: AbortSignal) => Promise<readonly PurchaseSuggestion<string>[]>>()
        .mockReturnValueOnce(stale.promise)
        .mockResolvedValueOnce([flour])
        .mockReturnValueOnce(pending.promise)
      const { state, options } = scope.run(() => usePurchaseSuggestions(() => search, () => query.value))!

      query.value = 'пшеничная'
      await vi.advanceTimersByTimeAsync(200)
      query.value = 'пшеничная мука'
      expect(search.mock.calls[0]?.[1].aborted).toBe(true)
      await vi.advanceTimersByTimeAsync(200)
      expect(options.value).toEqual([flour])
      stale.resolve([{ key: 'stale', label: 'Старый ответ', value: 'stale' }])
      await Promise.resolve()
      expect(options.value).toEqual([flour])

      query.value = ''
      await vi.advanceTimersByTimeAsync(200)
      expect(search.mock.calls[2]?.[0]).toBe('')
      query.value = undefined
      expect(search.mock.calls[2]?.[1].aborted).toBe(true)
      expect(state.value.status).toBe('idle')
      expect(options.value).toEqual([])
    } finally {
      scope.stop()
      vi.useRealTimers()
    }
  })
})
