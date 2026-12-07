<script setup lang="ts">
import { nextTick, ref, useId } from 'vue'
import {
  purchaseQuantity, type PurchaseDraft, type PurchaseDraftItem, type PurchaseProductChoice, type PurchaseUnitChoice,
} from '../../composables/usePurchaseDraft'
import type { PurchaseSearch } from '../../composables/usePurchaseSuggestions'
import PurchaseLookupField from './PurchaseLookupField.vue'

const draft = defineModel<PurchaseDraft>({ required: true })
defineProps<{
  territories: readonly { code: string; name: string }[]
  territoriesPending: boolean
  territoriesError: boolean
  fieldErrors: Readonly<Record<string, string>>
  busy: boolean
  readOnly: boolean
  searchProducts?: PurchaseSearch<PurchaseProductChoice>
  searchUnits?: PurchaseSearch<PurchaseUnitChoice>
}>()
const emit = defineEmits<{
  'add-item': []
  'remove-item': [key: number]
  'retry-territories': []
  'submit': []
  'edit-field': [field: string]
}>()

const formId = useId()
const productId = (key: number) => `purchase-product-${formId}-${key}`
const quantityId = (key: number) => `purchase-quantity-${formId}-${key}`
const quantityErrors = ref(new Set<number>())
const addButton = ref<HTMLButtonElement>()

function quantityError(item: PurchaseDraftItem) {
  if (!quantityErrors.value.has(item.key)) return
  return purchaseQuantity(item.quantity, item.unit?.decimalPlaces).error
}

function editProduct(item: PurchaseDraftItem, index: number, text: string) {
  item.productText = text
  item.product = undefined
  emit('edit-field', `items.${index}.category_id`)
  emit('edit-field', `items.${index}.product_id`)
}

function chooseProduct(item: PurchaseDraftItem, product: PurchaseProductChoice) {
  item.description = product.kind === 'product' ? product.label : null
  item.product = product
  item.productText = product.label
}

function editUnit(item: PurchaseDraftItem, index: number, text: string) {
  item.unitText = text
  item.unit = undefined
  emit('edit-field', `items.${index}.unit`)
  emit('edit-field', `items.${index}.quantity`)
}

function chooseUnit(item: PurchaseDraftItem, unit: PurchaseUnitChoice) {
  item.unit = unit
  item.unitText = unit.label
  if (item.quantity.trim()) quantityErrors.value.add(item.key)
}

async function addItem() {
  emit('add-item')
  await nextTick()
  const item = draft.value.items.at(-1)
  if (item) document.getElementById(productId(item.key))?.focus()
}

async function removeItem(item: PurchaseDraftItem, index: number) {
  emit('remove-item', item.key)
  quantityErrors.value.delete(item.key)
  await nextTick()
  const next = draft.value.items[index] ?? draft.value.items.at(-1)
  const target = next ? document.getElementById(productId(next.key)) : addButton.value
  target?.focus()
}
</script>

<template>
  <form class="purchaseDraft" :aria-busy="busy" @submit.prevent="emit('submit')">
    <fieldset class="draftFields" :disabled="busy || readOnly">
      <section class="purchaseSection" :aria-labelledby="`${formId}-destination`">
        <h2 :id="`${formId}-destination`">Доставка</h2>
        <div class="destination">
          <label class="field">
            <span :id="`${formId}-territory-label`">Город или регион доставки</span>
            <select
              v-model="draft.territoryCode" :disabled="territoriesPending || territoriesError"
              :aria-busy="territoriesPending"
              :aria-labelledby="`${formId}-territory-label`"
              :aria-invalid="fieldErrors['destination.territory_code'] ? true : undefined"
              :aria-describedby="fieldErrors['destination.territory_code'] ? `${formId}-territory-error` : undefined"
              @change="emit('edit-field', 'destination.territory_code')"
            >
              <option value="">{{ territoriesPending ? 'Загрузка…' : 'Выберите территорию' }}</option>
              <option v-for="territory in territories" :key="territory.code" :value="territory.code">
                {{ territory.name }}
              </option>
            </select>
            <small v-if="fieldErrors['destination.territory_code']" :id="`${formId}-territory-error`" role="status">
              {{ fieldErrors['destination.territory_code'] }}
            </small>
          </label>
          <label class="field address">
            <span :id="`${formId}-address-label`">Адрес доставки</span>
            <input
              v-model="draft.address" autocomplete="off" maxlength="500"
              :aria-labelledby="`${formId}-address-label`"
              :aria-invalid="fieldErrors['destination.address'] ? true : undefined"
              :aria-describedby="fieldErrors['destination.address'] ? `${formId}-address-error` : undefined"
              @input="emit('edit-field', 'destination.address')"
            >
            <small v-if="fieldErrors['destination.address']" :id="`${formId}-address-error`" role="status">
              {{ fieldErrors['destination.address'] }}
            </small>
          </label>
          <label class="field">
            <span :id="`${formId}-date-label`">Нужно к</span>
            <input
              v-model="draft.neededBy" type="date"
              :aria-labelledby="`${formId}-date-label`"
              :aria-invalid="fieldErrors.needed_by ? true : undefined"
              :aria-describedby="fieldErrors.needed_by ? `${formId}-date-error` : undefined"
              @input="emit('edit-field', 'needed_by')"
            >
            <small v-if="fieldErrors.needed_by" :id="`${formId}-date-error`" role="status">{{ fieldErrors.needed_by }}</small>
          </label>
        </div>
        <p v-if="territoriesError" class="territoriesError" role="status">
          Не удалось загрузить территории.
          <button type="button" class="gb textBtn" @click="emit('retry-territories')">Повторить</button>
        </p>
      </section>

      <section class="purchaseSection" :aria-labelledby="`${formId}-items`">
        <h2 :id="`${formId}-items`">Позиции заказа</h2>
        <table class="positionsTable" :aria-labelledby="`${formId}-items`">
          <colgroup><col><col class="quantityColumn"><col class="unitColumn"><col class="removeColumn"></colgroup>
          <thead>
            <tr>
              <th :id="`${formId}-product-column`" scope="col">Товар</th>
              <th scope="col">
                <span :id="`${formId}-quantity-column`" class="visuallyHidden">Количество</span>
                <span class="wideQuantity" aria-hidden="true">Количество</span><span class="shortQuantity" aria-hidden="true">Кол-во</span>
              </th>
              <th :id="`${formId}-unit-column`" scope="col">Единица</th>
              <th scope="col"><span class="visuallyHidden">Действия</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(item, index) in draft.items" :key="item.key" :aria-label="`Позиция ${index + 1}`">
              <td>
                <PurchaseLookupField
                  :id="productId(item.key)" label="Товар" :labelled-by="`${formId}-product-column`"
                  :text="item.productText" :search="searchProducts"
                  :error="fieldErrors[`items.${index}.category_id`] || fieldErrors[`items.${index}.product_id`]"
                  @edit="text => editProduct(item, index, text)"
                  @choose="product => chooseProduct(item, product)"
                />
              </td>
              <td>
                <div class="field">
                  <input
                    v-model="item.quantity" name="Количество" inputmode="decimal" autocomplete="off"
                    :aria-labelledby="`${formId}-quantity-column`"
                    :aria-invalid="quantityError(item) || fieldErrors[`items.${index}.quantity`] ? true : undefined"
                    :aria-describedby="quantityError(item) || fieldErrors[`items.${index}.quantity`] ? quantityId(item.key) : undefined"
                    @blur="quantityErrors.add(item.key)"
                    @input="emit('edit-field', `items.${index}.quantity`)"
                  >
                  <small v-if="quantityError(item) || fieldErrors[`items.${index}.quantity`]" :id="quantityId(item.key)" role="status">
                    {{ quantityError(item) || fieldErrors[`items.${index}.quantity`] }}
                  </small>
                </div>
              </td>
              <td>
                <PurchaseLookupField
                  class="unitLookup" label="Единица" :labelled-by="`${formId}-unit-column`"
                  :text="item.unitText" :search="searchUnits" allow-empty-query
                  :error="fieldErrors[`items.${index}.unit`]"
                  @edit="text => editUnit(item, index, text)"
                  @choose="unit => chooseUnit(item, unit)"
                />
              </td>
              <td>
                <button type="button" class="gb textBtn removeItem"
                  :aria-label="`Убрать позицию ${index + 1}`" @click="removeItem(item, index)">×</button>
              </td>
            </tr>
          </tbody>
        </table>
        <button ref="addButton" type="button" class="gb soft" :disabled="draft.items.length >= 100"
          @click="addItem">Добавить товар</button>
      </section>
    </fieldset>
    <slot />
  </form>
</template>

<style scoped>
.purchaseDraft,
.draftFields,
.purchaseSection {
  display: grid;
  gap: 12px;
}

.purchaseSection {
  border-top: 1px solid var(--line);
  padding-block: 14px;
}

.purchaseSection h2 {
  font-size: 1.125rem;
  letter-spacing: -0.02em;
}

.destination {
  display: grid;
  gap: 10px;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.5fr) minmax(0, 9.5rem);
}

.positionsTable {
  width: 100%;
  border-collapse: collapse;
  table-layout: fixed;
}

.positionsTable tr { border-bottom: 1px solid var(--line); }
.positionsTable :is(th, td) { min-width: 0; padding: 6px 6px 6px 0; text-align: start; vertical-align: top; }
.positionsTable :is(th, td):last-child { padding-inline-end: 0; }
.positionsTable th { padding-block: 4px; color: var(--ink); font-size: 13px; font-weight: 685; }
.positionsTable small { overflow-wrap: anywhere; }
.quantityColumn { width: clamp(95px, 13cqw, 130px); }
.unitColumn { width: clamp(70px, 11cqw, 112px); }
.removeColumn { width: 44px; }
.positionsTable .removeItem { width: 100%; min-height: 44px; padding: 0; font-size: 19px; }
.shortQuantity { display: none; }
.visuallyHidden { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }

.positionsTable :deep(.suggestions) {
  min-width: min(185px, 75cqw);
}

.unitLookup :deep(.suggestions) {
  inset-inline: auto 0;
}

.purchaseSection > button {
  justify-self: start;
}

.field [aria-invalid="true"] {
  border-color: currentColor;
}

@container (max-width: 580px) {
  .destination { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .address { grid-column: 1 / -1; }
}

@container (max-width: 450px) {
  .positionsTable :is(th, td) { padding-inline-end: 5px; }
  .positionsTable :deep(input) { padding-inline: 5px; }
  .wideQuantity { display: none; }
  .shortQuantity { display: inline; }
  .quantityColumn { width: 52px; }
  .unitColumn { width: 57px; }
  .removeColumn { width: 34px; }
}

@media (pointer: coarse) {
  .positionsTable :deep(input) { min-height: 44px; }
}
</style>
