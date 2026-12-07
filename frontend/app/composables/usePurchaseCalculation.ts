import { shallowRef } from 'vue'
import type { PurchaseCalculation, PurchaseOrder } from './usePurchaseApi'

export function usePurchaseCalculation(readOrder: () => PurchaseOrder | undefined) {
  const calculation = shallowRef<PurchaseCalculation>()
  let generation = 0

  function clear() {
    generation++
    calculation.value = undefined
  }

  function begin(order: PurchaseOrder, sessionCurrent: () => boolean) {
    const requestGeneration = ++generation
    function current() {
      const active = readOrder()
      return sessionCurrent() && generation === requestGeneration && active?.id === order.id && active.revision === order.revision
    }

    function apply(value: PurchaseCalculation) {
      if (!current() || value.order_id !== order.id || value.revision !== order.revision) return false
      calculation.value = value
      return true
    }
    return { current, apply }
  }

  return { calculation, clear, begin }
}
