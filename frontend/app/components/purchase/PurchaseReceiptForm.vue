<script setup lang="ts">
import { computed, nextTick, ref, useId } from 'vue'
import type { PurchaseReceiptInput, PurchaseVariant } from '../../composables/usePurchaseApi'
import { estimateAmount, estimateDecimal, estimateQuantity, estimateUnit } from '../../composables/usePurchaseEstimateDisplay'
import {
  receiptDecimal, receiptDeliveryKopecks, receiptGrossUnitPrice, receiptLineKopecks, receiptRubles,
} from '../../composables/usePurchaseReceiptAmounts'

const props = defineProps<{
  variant: PurchaseVariant
  busy: boolean
  needsReload: boolean
  error: string
  fieldErrors: Readonly<Record<string, string>>
}>()
const emit = defineEmits<{
  submit: [values: Omit<PurchaseReceiptInput, 'revision' | 'request_key'>]
  editField: [field: string]
  back: []
  reload: []
}>()
const formId = useId()
const form = ref<HTMLFormElement>()
const today = new Date()
const receivedOn = ref(new Date(today.getTime() - today.getTimezoneOffset() * 60000).toISOString().slice(0, 10))
const quantities = ref(props.variant.allocations.map(row => row.quantity))
const prices = ref(props.variant.allocations.map(row => receiptGrossUnitPrice(row.unit_price)))
const costs = ref(props.variant.shipments.map(row => row.cost.amount ?? ''))
const validation = ref<Record<string, string>>({})
const errors = computed(() => ({ ...validation.value, ...props.fieldErrors }))
const wholeUnits = new Set(['piece', 'bag', 'pack', 'box', 'pallet'])

const amounts = computed(() => {
  const allocations = props.variant.allocations.map((allocation, index) => {
    const quantity = receiptDecimal(quantities.value[index] ?? '', wholeUnits.has(allocation.unit) ? 0 : 6)
    const price = receiptDecimal(prices.value[index] ?? '', 14, 13)
    const sum = quantity === undefined || price === undefined ? undefined : receiptLineKopecks(allocation, quantity, price)
    return { allocation, quantity, price, sum }
  })
  const shipments = props.variant.shipments.map((shipment, index) => ({
    shipment_id: shipment.id, cost: receiptDecimal(costs.value[index] ?? '', 2, 30),
  }))
  const complete = allocations.every(row => row.sum !== undefined) && shipments.every(row => row.cost !== undefined)
  const total = complete ? allocations.reduce((sum, row) => sum + (row.sum ?? 0n), 0n)
    + shipments.reduce((sum, row) => sum + receiptDeliveryKopecks(row.cost!), 0n) : undefined
  return { allocations, shipments, total }
})

function edit(field: string) {
  delete validation.value[field]
  emit('editField', field)
}

async function submit() {
  if (props.busy || props.needsReload) return
  const fields: Record<string, string> = {}
  if (!receivedOn.value) fields.received_on = 'Укажите дату.'
  const { allocations, shipments } = amounts.value
  allocations.forEach(({ allocation, quantity, price, sum }, index) => {
    if (quantity === undefined) {
      fields[`allocations.${index}.quantity`] = wholeUnits.has(allocation.unit)
        ? 'Введите целое количество.' : 'Введите количество.'
    }
    if (price === undefined) fields[`allocations.${index}.unit_price`] = 'Введите цену.'
    if (quantity !== undefined && price !== undefined && sum === undefined) {
      fields[`allocations.${index}.unit_price`] = 'Проверьте единицу цены.'
    }
  })
  shipments.forEach(({ cost }, index) => {
    if (cost === undefined) fields[`shipments.${index}.cost`] = 'Введите сумму в рублях и копейках.'
  })
  validation.value = fields
  if (Object.keys(fields).length) {
    await nextTick()
    form.value?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus()
    return
  }
  emit('submit', {
    received_on: receivedOn.value,
    allocations: allocations.map(({ allocation, quantity, price }) => ({
      allocation_id: allocation.id, quantity: quantity!, unit_price: price!,
    })),
    shipments: shipments.map(({ shipment_id, cost }) => ({ shipment_id, cost: cost! })),
  })
}
</script>

<template>
  <form ref="form" class="receiptForm" :aria-busy="busy" novalidate @submit.prevent="submit">
    <fieldset class="receiptFields" :disabled="busy || needsReload">
      <label class="field receiptDate">
        <span :id="`${formId}-date-label`">Дата получения</span>
        <input v-model="receivedOn" type="date" required
          :aria-labelledby="`${formId}-date-label`"
          :aria-invalid="Boolean(errors.received_on)" :aria-describedby="errors.received_on ? `${formId}-date-error` : undefined"
          @input="edit('received_on')">
        <small v-if="errors.received_on" :id="`${formId}-date-error`">{{ errors.received_on }}</small>
      </label>

      <section class="receiptSection" :aria-labelledby="`${formId}-items`">
        <h2 :id="`${formId}-items`">Позиции поставки</h2>
        <table class="receiptTable" :aria-labelledby="`${formId}-items`">
          <colgroup><col><col class="receivedColumn"><col class="priceColumn"><col class="sumColumn"></colgroup>
          <thead>
            <tr>
              <th scope="col">Товар</th>
              <th scope="col"><span :id="`${formId}-quantity-label`">Получено</span><small>План</small></th>
              <th scope="col" aria-label="Цена за единицу в рублях">
                <span :id="`${formId}-price-label`" class="visuallyHidden">Цена за единицу в рублях</span>
                <span aria-hidden="true">За ед.<span class="wideLabel">, ₽</span></span>
              </th>
              <th scope="col" aria-label="Сумма в рублях" class="positionSum">Сумма<span class="wideLabel" aria-hidden="true">, ₽</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="({ allocation, sum }, index) in amounts.allocations" :key="allocation.id">
              <th scope="row">
                <span :id="`${formId}-product-${index}`">{{ allocation.labels.product_name || 'Товар' }}</span>
                <small>{{ allocation.labels.supplier_name }}</small>
              </th>
              <td>
                <input v-model="quantities[index]" inputmode="decimal" required
                  :aria-labelledby="`${formId}-quantity-label ${formId}-product-${index}`"
                  :aria-invalid="Boolean(errors[`allocations.${index}.quantity`])"
                  :aria-describedby="`${formId}-plan-${index}${errors[`allocations.${index}.quantity`] ? ` ${formId}-quantity-error-${index}` : ''}`"
                  @input="edit(`allocations.${index}.quantity`)">
                <small :id="`${formId}-plan-${index}`">{{ estimateQuantity(allocation.quantity, allocation.unit) }}</small>
                <small v-if="errors[`allocations.${index}.quantity`]" :id="`${formId}-quantity-error-${index}`">
                  {{ errors[`allocations.${index}.quantity`] }}
                </small>
              </td>
              <td>
                <input v-model="prices[index]" inputmode="decimal" required
                  :aria-labelledby="`${formId}-price-label ${formId}-product-${index}`"
                  :aria-invalid="Boolean(errors[`allocations.${index}.unit_price`])"
                  :aria-describedby="[
                    allocation.unit_price.unit !== allocation.unit ? `${formId}-unit-${index}` : '',
                    errors[`allocations.${index}.unit_price`] ? `${formId}-price-error-${index}` : '',
                  ].filter(Boolean).join(' ') || undefined"
                  @input="edit(`allocations.${index}.unit_price`)">
                <small v-if="allocation.unit_price.unit && allocation.unit_price.unit !== allocation.unit"
                  :id="`${formId}-unit-${index}`">₽/{{ estimateUnit(allocation.unit_price.unit) }}</small>
                <small v-if="errors[`allocations.${index}.unit_price`]" :id="`${formId}-price-error-${index}`">
                  {{ errors[`allocations.${index}.unit_price`] }}
                </small>
              </td>
              <td class="positionSum">{{ sum === undefined ? '—' : estimateDecimal(receiptRubles(sum)) }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section class="receiptSection" :aria-labelledby="`${formId}-delivery`">
        <h2 :id="`${formId}-delivery`">Доставка</h2>
        <div class="deliveryFields">
          <label v-for="(shipment, index) in variant.shipments" :key="shipment.id" class="field">
            <span :id="`${formId}-cost-label-${index}`">{{ [shipment.supplier_name, shipment.warehouse].filter(Boolean).join(' · ') }}, ₽</span>
            <input v-model="costs[index]" inputmode="decimal" required
              :aria-labelledby="`${formId}-cost-label-${index}`"
              :aria-invalid="Boolean(errors[`shipments.${index}.cost`])"
              :aria-describedby="errors[`shipments.${index}.cost`] ? `${formId}-cost-error-${index}` : undefined"
              @input="edit(`shipments.${index}.cost`)">
            <small v-if="errors[`shipments.${index}.cost`]" :id="`${formId}-cost-error-${index}`">
              {{ errors[`shipments.${index}.cost`] }}
            </small>
          </label>
        </div>
      </section>
    </fieldset>

    <p class="receiptTotal">
      Фактический итог с НДС ·
      <output aria-label="Фактический итог с НДС">{{ amounts.total === undefined ? '—' : estimateAmount(receiptRubles(amounts.total), 'RUB') }}</output>
    </p>
    <p v-if="error" role="alert">{{ error }}</p>
    <div class="receiptActions">
      <button type="submit" class="gb primary" :disabled="busy || needsReload">{{ busy ? 'Сохраняем…' : 'Сохранить сделку' }}</button>
      <button type="button" class="gb textBtn" :disabled="busy" @click="emit('back')">К поставке</button>
      <button v-if="needsReload" type="button" class="gb soft" :disabled="busy" @click="emit('reload')">Открыть актуальную версию</button>
    </div>
  </form>
</template>

<style scoped>
.receiptForm, .receiptFields, .receiptSection { display: grid; gap: 12px; min-width: 0; }
.receiptFields { border: 0; margin: 0; padding: 0; }
.receiptDate { max-width: 16rem; }
.receiptSection { border-top: 1px solid var(--line); padding-block: 14px; }
.receiptSection h2 { font-size: 1.125rem; letter-spacing: -0.02em; }
.receiptTable { width: 100%; border-collapse: collapse; table-layout: fixed; }
.receiptTable tr { border-bottom: 1px solid var(--line); }
.receiptTable :is(th, td) { min-width: 0; padding: 6px 6px 6px 0; text-align: start; vertical-align: top; overflow-wrap: anywhere; }
.receiptTable :is(th, td):last-child { padding-inline-end: 0; }
.receiptTable thead th { padding-block: 4px; font-size: 13px; font-weight: 685; }
.receiptTable tbody th { font-weight: 500; }
.receiptTable tbody :is(th, .positionSum) { padding-block-start: 16px; }
.receiptTable small { display: block; color: var(--muted); }
.receiptTable td > small { margin-block-start: 5px; }
.receiptTable .positionSum { text-align: end; font-variant-numeric: tabular-nums; }
.receivedColumn, .priceColumn { width: clamp(90px, 16cqw, 160px); }
.sumColumn { width: clamp(74px, 14cqw, 145px); }
.deliveryFields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(150px, 100%), 1fr)); gap: 10px; }
.receiptTotal {
  margin: 0;
  padding: 6px 10px;
  border-radius: 8px;
  background: var(--soft);
  font-weight: 685;
  overflow-wrap: anywhere;
}
.receiptActions { display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px; }
.receiptForm [aria-invalid="true"] { border-color: currentColor; }
.visuallyHidden { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
@container (max-width: 520px) {
  .receiptTable :is(th, td) { padding-inline-end: 5px; }
  .wideLabel { display: none; }
  .receiptTable input { padding-inline: 5px; min-height: 44px; }
  .receivedColumn { width: 69px; }
  .priceColumn { width: 58px; }
  .sumColumn { width: 56px; }
}
</style>
