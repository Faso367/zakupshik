import { ref } from 'vue'

export type PurchaseProductChoice =
  | { kind: 'category'; categoryId: string; label: string }
  | { kind: 'product'; categoryId: string; productId: string; label: string; categoryLabel: string }

export interface PurchaseUnitChoice {
  code: string
  label: string
  decimalPlaces?: number
}

export interface PurchaseDraftItem {
  key: number
  id?: string
  description?: string | null
  productText: string
  product?: PurchaseProductChoice
  quantity: string
  unitText: string
  unit?: PurchaseUnitChoice
}

export interface PurchaseDraft {
  territoryCode: string
  address: string
  neededBy: string
  items: PurchaseDraftItem[]
}

export function purchaseQuantity(value: string, decimalPlaces = 6) {
  const input = value.trim().replace(',', '.')
  if (!/^\d+(?:\.\d+)?$/.test(input)) {
    return { error: 'Введите количество, например 100 или 1,5.' } as const
  }

  const [whole, fraction = ''] = input.split('.')
  const integer = whole!.replace(/^0+(?=\d)/, '')
  const decimals = fraction.replace(/0+$/, '')
  if (integer === '0' && !decimals) return { error: 'Введите количество больше нуля.' } as const
  if (integer.length > 12) return { error: 'Укажите не более 12 цифр до запятой.' } as const
  if (decimalPlaces === 0 && decimals) return { error: 'Для этой единицы нужно целое количество.' } as const
  if (decimals.length > decimalPlaces) {
    return { error: `Допустимо не более ${decimalPlaces} знаков после запятой.` } as const
  }

  return { value: decimals ? `${integer}.${decimals}` : integer } as const
}

export function usePurchaseDraft() {
  let nextKey = 0
  const newItem = (): PurchaseDraftItem => ({
    key: nextKey++, productText: '', quantity: '', unitText: '',
  })
  const draft = ref<PurchaseDraft>({ territoryCode: '', address: '', neededBy: '', items: [] })

  function addItem() {
    const item = newItem()
    draft.value.items.push(item)
    return item.key
  }

  function removeItem(key: number) {
    const index = draft.value.items.findIndex(item => item.key === key)
    if (index >= 0) draft.value.items.splice(index, 1)
  }

  function replace(values: Omit<PurchaseDraft, 'items'>, items: Omit<PurchaseDraftItem, 'key'>[]) {
    draft.value = { ...values, items: items.map(item => ({ ...item, key: nextKey++ })) }
    if (!items.length) addItem()
  }

  function clear() {
    draft.value = { territoryCode: '', address: '', neededBy: '', items: [] }
  }

  return { draft, addItem, removeItem, replace, clear }
}
