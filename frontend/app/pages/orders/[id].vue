<script setup lang="ts">
import { navigateTo, useHead, useRoute } from '#app'
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import PurchaseAgreedVariant from '../../components/purchase/PurchaseAgreedVariant.vue'
import PurchaseDraftForm from '../../components/purchase/PurchaseDraftForm.vue'
import PurchaseEstimate from '../../components/purchase/PurchaseEstimate.vue'
import type { QuoteValues } from '../../components/purchase/PurchaseQuoteEditor.vue'
import PurchaseReceiptForm from '../../components/purchase/PurchaseReceiptForm.vue'
import { useCatalog, useCatalogRead } from '../../composables/useCatalog'
import {
  purchaseError, purchaseOrderStatus, usePurchaseApi, type PurchaseAllocation, type PurchaseConfirmation,
  type PurchaseOfferQuoteValues, type PurchaseOrder, type PurchaseOrderUpdate, type PurchaseQuote,
  type PurchaseReceiptInput, type PurchaseShipment,
} from '../../composables/usePurchaseApi'
import { usePurchaseCalculation } from '../../composables/usePurchaseCalculation'
import { purchaseQuantity, usePurchaseDraft, type PurchaseDraftItem, type PurchaseUnitChoice } from '../../composables/usePurchaseDraft'
import { itemQuoteUnit } from '../../composables/usePurchaseEstimateDisplay'
import { usePurchaseScope } from '../../composables/usePurchaseScope'
import { catalogDate, catalogTerritoryLabel } from '../../utils/catalogDisplay'
import { catalogQueryValue } from '../../utils/catalogRoute'

definePageMeta({ middleware: 'auth' })
useHead({ title: 'Заказ — Маршрут закупок' })

const route = useRoute()
const id = computed(() => String(route.params.id))
const { scope, capture } = usePurchaseScope(() => id.value)
const api = usePurchaseApi()
const catalog = useCatalog()
const { data: territories, pending: territoriesPending, error: territoriesError, reload: reloadTerritories } =
  useCatalogRead(() => scope.value, catalog.territories)

const order = shallowRef<PurchaseOrder>()
const loading = ref(false)
const operation = ref<'save' | 'calculate' | 'quote' | 'confirm' | 'receive' | undefined>()
const busy = computed(() => loading.value || operation.value !== undefined)
const dirty = ref(false)
const notFound = ref(false)
const needsReload = ref(false)
const readError = ref('')
const saveError = ref('')
const saveMessage = ref('')
const estimateError = ref('')
const estimateMessage = ref('')
const confirmation = shallowRef<PurchaseConfirmation>()
const confirmationError = ref('')
const receiptOpen = ref(false)
const receiptMounted = ref(false)
const receiptError = ref('')
const receiptFields = ref<Record<string, string>>({})
const receivedDealId = ref<string>()
const errors = ref<Record<string, string>>({})
const formVersion = ref(0)
const title = ref<HTMLHeadingElement>()
const saveNotice = ref<HTMLParagraphElement>()
const estimateNotice = ref<HTMLParagraphElement>()
const { draft, addItem, removeItem, replace, clear } = usePurchaseDraft()
const writable = computed(() => order.value?.status === 'draft')
const estimate = usePurchaseCalculation(() => order.value)
const { calculation } = estimate
const deliveryAddress = computed(() => {
  const destination = order.value?.destination
  const territory = destination?.territory_code
  return [territory && catalogTerritoryLabel(territory, territories.value ?? []), destination?.address].filter(Boolean).join(', ')
})
const selectedVariant = computed(() => catalogQueryValue(route.query, 'variant_id'))
const itemLabels = computed(() => Object.fromEntries(draft.value.items.flatMap(row => row.id
  ? [[row.id, row.product?.label || row.description || 'Товар']]
  : [])))
type RequestScope = NonNullable<ReturnType<typeof capture>>
let showingOrder = false
let categoryNames = new Map<string, string>()
let unitsByCode = new Map<string, PurchaseUnitChoice>()
const writeKeys = new Map<'confirm' | 'receive', { signature: string; key: string }>()

function requestKey(action: 'confirm' | 'receive', body: object) {
  const signature = JSON.stringify(body)
  let saved = writeKeys.get(action)
  if (!saved || saved.signature !== signature) {
    saved = { signature, key: crypto.randomUUID() }
    writeKeys.set(action, saved)
  }
  return saved.key
}

watch(draft, () => {
  if (!showingOrder && order.value) {
    dirty.value = true
    estimate.clear()
    estimateError.value = ''
    estimateMessage.value = ''
    saveMessage.value = ''
  }
}, { deep: true, flush: 'sync' })

watch(scope, (owner) => {
  order.value = undefined
  clear()
  estimate.clear()
  dirty.value = false
  loading.value = false
  operation.value = undefined
  notFound.value = false
  needsReload.value = false
  readError.value = ''
  saveError.value = ''
  saveMessage.value = ''
  estimateError.value = ''
  estimateMessage.value = ''
  confirmation.value = undefined
  confirmationError.value = ''
  receiptOpen.value = false
  receiptMounted.value = false
  receiptError.value = ''
  receiptFields.value = {}
  receivedDealId.value = undefined
  writeKeys.clear()
  errors.value = {}
  categoryNames = new Map()
  unitsByCode = new Map()
  if (owner) void load()
}, { immediate: true, flush: 'sync' })

function showOrder(value: PurchaseOrder) {
  order.value = value
  const items = value.items.map((row): Omit<PurchaseDraftItem, 'key'> => {
    const categoryLabel = categoryNames.get(row.category_id) ?? 'Категория'
    const label = row.product_id ? row.description ?? `Товар · ${categoryLabel}` : categoryLabel
    const unit = unitsByCode.get(row.unit) ?? { code: row.unit, label: row.unit }
    return {
      id: row.id,
      quantity: row.quantity,
      description: row.description,
      productText: row.needs_reselection ? '' : label,
      product: row.needs_reselection ? undefined : row.product_id
        ? { kind: 'product', productId: row.product_id, categoryId: row.category_id, label, categoryLabel }
        : { kind: 'category', categoryId: row.category_id, label },
      unitText: unit.label,
      unit,
    }
  })
  showingOrder = true
  replace({
    territoryCode: value.destination.territory_code ?? '',
    address: value.destination.address ?? '',
    neededBy: value.needed_by ?? '',
  }, items)
  showingOrder = false
  dirty.value = false
  errors.value = Object.fromEntries(value.items.flatMap((row, index) => row.needs_reselection
    ? [[`items.${index}.category_id`, 'Товар или категория больше недоступны. Выберите заново.']]
    : []))
  formVersion.value++
}

async function load() {
  const request = capture()
  if (!request || busy.value) return
  const orderId = id.value
  notFound.value = !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(orderId)
  if (notFound.value) return

  readError.value = ''
  estimate.clear()
  estimateError.value = ''
  estimateMessage.value = ''
  loading.value = true
  try {
    const value = await api.get(orderId, request.signal)
    if (!request.current()) return
    if (value.status === 'draft') {
      const [categories, popularUnits] = await Promise.all([
        catalog.categories(request.signal),
        api.units('', request.signal),
      ])
      if (!request.current()) return
      const popularCodes = new Set(popularUnits.map(unit => unit.code))
      const otherCodes = new Set(value.items.map(row => row.unit).filter(code => !popularCodes.has(code)))
      const otherUnits = await Promise.all([...otherCodes].map(async (code) =>
        (await api.units(code, request.signal)).find(unit => unit.code === code),
      ))
      if (!request.current()) return
      categoryNames = new Map(categories.map(category => [category.id, category.name]))
      unitsByCode = new Map(popularUnits.map(unit => [unit.code, unit]))
      for (const unit of otherUnits) {
        if (unit) unitsByCode.set(unit.code, unit)
      }
    }
    showOrder(value)
    saveError.value = ''
    saveMessage.value = ''
    needsReload.value = false
    confirmation.value = undefined
    receiptOpen.value = false
    receiptMounted.value = false
    receiptError.value = ''
    receiptFields.value = {}
    if (value.status === 'draft') await readEstimate(request, value, true)
    else await readConfirmation(request, value)
    await nextTick()
    if (request.current() && !calculation.value?.variants.some(variant => variant.id === selectedVariant.value)) {
      title.value?.focus({ preventScroll: true })
    }
  } catch (error) {
    request.handleSessionError(error)
    if (!request.current()) return
    if (purchaseError(error)?.status === 404) {
      notFound.value = true
      order.value = undefined
      clear()
    } else {
      readError.value = 'Не удалось загрузить заказ.'
    }
  } finally {
    if (request.current()) loading.value = false
  }
}

function updateBody(revision: number): PurchaseOrderUpdate | undefined {
  const fields: Record<string, string> = {}
  const items: PurchaseOrderUpdate['items'] = []
  const rows = draft.value.items
  const first = rows[0]
  const untouched = rows.length === 1 && first && !first.id && !first.productText.trim()
    && !first.quantity.trim() && !first.unitText.trim()

  if (!untouched) rows.forEach((row, index) => {
    const prefix = `items.${index}`
    const { product, unit } = row
    if (!product) fields[`${prefix}.category_id`] = 'Выберите товар из подсказок.'
    if (!unit) fields[`${prefix}.unit`] = 'Выберите единицу из подсказок.'
    const quantity = purchaseQuantity(row.quantity, unit?.decimalPlaces)
    if (quantity.error) fields[`${prefix}.quantity`] = quantity.error
    if (!product || !unit || !quantity.value) return

    items.push({
      id: row.id,
      category_id: product.categoryId,
      product_id: product.kind === 'product' ? product.productId : null,
      description: row.description ?? null,
      quantity: quantity.value,
      unit: unit.code,
    })
  })

  errors.value = fields
  if (Object.keys(fields).length) return
  return {
    revision,
    destination: { territory_code: draft.value.territoryCode || null, address: draft.value.address.trim() || null },
    needed_by: draft.value.neededBy || null,
    items,
  }
}

async function saveDraft(request: RequestScope, current: PurchaseOrder, body: PurchaseOrderUpdate) {
  const updated = await api.update(current.id, body, request.signal)
  if (!request.current() || order.value !== current) return
  for (const { unit } of draft.value.items) {
    if (unit) unitsByCode.set(unit.code, unit)
  }
  estimate.clear()
  showOrder(updated)
  saveMessage.value = 'Черновик сохранён.'
  return updated
}

async function readEstimate(request: RequestScope, current: PurchaseOrder, restore = false) {
  const pending = estimate.begin(current, request.current)
  try {
    const result = await (restore ? api.calculation(current.id, request.signal)
      : api.calculate(current.id, current.revision, request.signal))
    if (pending.current() && !pending.apply(result)) {
      estimate.clear()
      estimateError.value = 'Версия сметы изменилась. Откройте актуальный заказ.'
      needsReload.value = true
    }
  } catch (error) {
    request.handleSessionError(error)
    if (!pending.current()) return
    if (!restore) throw error
    const failure = purchaseError(error)
    if (failure?.status === 404) return
    estimateError.value = failure?.status === 409
      ? 'Сохранённая смета устарела. Рассчитайте заказ заново.'
      : 'Не удалось открыть сохранённую смету. Можно рассчитать заказ заново.'
  }
}

function writeFailure(error: unknown, writingDraft: boolean) {
  const failure = purchaseError(error)
  if (failure?.status === 409 || failure?.status === 404) {
    needsReload.value = true
    const message = failure.status === 404 ? 'Заказ или данные сметы больше недоступны.'
      : writingDraft ? 'Заказ изменился. Открытие актуальной версии заменит введённые поля.'
        : 'Смета устарела. Откройте актуальную версию заказа.'
    if (writingDraft) saveError.value = message
    else estimateError.value = message
  } else if (writingDraft && failure?.status === 422) {
    errors.value = Object.fromEntries(failure.fields.map(({ field }) => [field, 'Проверьте это поле.']))
    saveError.value = 'Проверьте выделенные поля.'
  } else if (writingDraft) {
    saveError.value = 'Не удалось сохранить черновик. Повторите попытку.'
  } else {
    estimateError.value = failure?.status === 422 ? 'Проверьте данные заказа или введённый ответ.'
      : 'Не удалось обновить смету. Повторите попытку.'
  }
}

async function save(calculate = false) {
  const request = capture()
  const current = order.value
  if (!request || !current || !writable.value || busy.value || needsReload.value) return

  saveError.value = ''
  saveMessage.value = ''
  estimateError.value = ''
  estimateMessage.value = ''
  const body = updateBody(current.revision)
  if (!body) {
    saveError.value = 'Проверьте выделенные поля.'
    return
  }
  if (calculate && !body.items.length) {
    saveError.value = 'Добавьте хотя бы один товар, чтобы рассчитать заказ.'
    return
  }

  operation.value = calculate ? 'calculate' : 'save'
  let writingDraft = !calculate || dirty.value
  try {
    const updated = writingDraft ? await saveDraft(request, current, body) : current
    if (!updated || !request.current()) return
    if (calculate) {
      writingDraft = false
      estimate.clear()
      await readEstimate(request, updated)
      if (request.current() && calculation.value) estimateMessage.value = 'Смета рассчитана.'
    }
    await nextTick()
    if (request.current()) (calculate ? estimateNotice : saveNotice).value?.focus({ preventScroll: true })
  } catch (error) {
    request.handleSessionError(error)
    if (request.current()) writeFailure(error, writingDraft)
  } finally {
    if (request.current()) operation.value = undefined
  }
}

type QuotePayload<Quote = PurchaseQuote> = Quote extends PurchaseQuote ? Omit<Quote, 'revision' | 'calculation_id'> : never

function itemQuote(variantId: string, allocation: PurchaseAllocation, values: QuoteValues) {
  const unit = itemQuoteUnit(allocation)
  if (!unit) return
  void updateQuote(allocation.id, {
    kind: 'item', variant_id: variantId, answered_on: values.answeredOn,
    price: { amount: values.amount, unit, currency: 'RUB', vat: values.vat, vat_rate: values.vatRate },
  })
}

function shipmentQuote(variantId: string, shipment: PurchaseShipment, values: QuoteValues) {
  void updateQuote(shipment.id, {
    kind: 'shipment', variant_id: variantId, answered_on: values.answeredOn,
    tariff: { amount: values.amount, unit: 'trip', currency: 'RUB', vat: values.vat, vat_rate: values.vatRate },
    arrives_by: values.arrivesBy, coverage_confirmed: values.coverageConfirmed ? true : undefined,
    method: values.external ? 'external' : undefined,
  })
}

function offerQuote(targetId: string, values: PurchaseOfferQuoteValues) {
  void updateQuote(targetId, { ...values, kind: 'offer' })
}

async function updateQuote(targetId: string, answer?: QuotePayload) {
  const request = capture()
  const current = order.value
  const snapshot = calculation.value
  if (!request || !current || !snapshot || !writable.value || dirty.value || needsReload.value || busy.value
    || snapshot.order_id !== current.id || snapshot.revision !== current.revision) return

  operation.value = 'quote'
  estimateError.value = ''
  estimateMessage.value = ''
  try {
    const updated = await (answer ? api.putQuote(current.id, targetId, {
      ...answer, calculation_id: snapshot.id, revision: current.revision,
    }, request.signal) : api.deleteQuote(current.id, targetId, current.revision, request.signal))
    if (!request.current() || order.value !== current || calculation.value !== snapshot) return
    estimate.clear()
    showOrder(updated)
    estimateMessage.value = answer ? 'Ответ сохранён.' : 'Ответ удалён.'
    await readEstimate(request, updated)
    await nextTick()
    if (request.current()) estimateNotice.value?.focus({ preventScroll: true })
  } catch (error) {
    request.handleSessionError(error)
    if (request.current()) writeFailure(error, false)
  } finally {
    if (request.current()) operation.value = undefined
  }
}

async function readConfirmation(request: RequestScope, current: PurchaseOrder) {
  confirmationError.value = ''
  try {
    const snapshot = await api.confirmation(current.id, request.signal)
    if (request.current() && order.value === current) {
      confirmation.value = snapshot
      receivedDealId.value = snapshot.deal_id ?? undefined
    }
  } catch (error) {
    request.handleSessionError(error)
    if (request.current() && order.value === current) {
      confirmationError.value = 'Не удалось загрузить согласованный вариант.'
    }
  }
}

async function confirmVariant(variantId: string, acceptSurplus: boolean) {
  const request = capture()
  const current = order.value
  const snapshot = calculation.value
  if (!request || !current || !snapshot || !writable.value || dirty.value || needsReload.value || busy.value
    || snapshot.order_id !== current.id || snapshot.revision !== current.revision) return
  const variant = snapshot.variants.find(item => item.id === variantId)
  if (variant?.status !== 'complete' || !variant.total || (variant.surplus.length > 0 && !acceptSurplus)) return

  const body = { revision: current.revision, calculation_id: snapshot.id, variant_id: variantId, accept_surplus: acceptSurplus }
  operation.value = 'confirm'
  estimateError.value = ''
  estimateMessage.value = ''
  try {
    const updated = await api.confirm(current.id, { ...body, request_key: requestKey('confirm', body) }, request.signal)
    if (!request.current() || order.value !== current) return
    estimate.clear()
    showOrder(updated)
    writeKeys.delete('confirm')
    await readConfirmation(request, updated)
    await nextTick()
    if (request.current()) title.value?.focus({ preventScroll: true })
  } catch (error) {
    request.handleSessionError(error)
    if (!request.current()) return
    const failure = purchaseError(error)
    needsReload.value = failure?.status === 404 || failure?.status === 409
    estimateError.value = needsReload.value ? 'Заказ или смета изменились. Откройте актуальную версию заказа.'
      : 'Не удалось согласовать вариант. Повторите попытку.'
  } finally {
    if (request.current()) operation.value = undefined
  }
}

async function showReceipt(open: boolean) {
  if ((open && (!confirmation.value || order.value?.status !== 'awaiting_delivery')) || busy.value) return
  const request = capture()
  if (!request) return
  if (open) receiptMounted.value = true
  receiptOpen.value = open
  await nextTick()
  if (request.current()) title.value?.focus()
}

async function receive(values: Omit<PurchaseReceiptInput, 'revision' | 'request_key'>) {
  const request = capture()
  const current = order.value
  if (!request || current?.status !== 'awaiting_delivery' || !confirmation.value || !receiptOpen.value
    || needsReload.value || busy.value) return

  const body = { ...values, revision: current.revision }
  operation.value = 'receive'
  receiptError.value = ''
  receiptFields.value = {}
  try {
    const deal = await api.receive(current.id, { ...body, request_key: requestKey('receive', body) }, request.signal)
    if (!request.current() || order.value !== current) return
    receivedDealId.value = deal.id
    receiptOpen.value = false
    receiptMounted.value = false
    order.value = { ...current, status: 'received' }
    writeKeys.delete('receive')
    await navigateTo(`/purchases/${deal.id}`)
  } catch (error) {
    request.handleSessionError(error)
    if (!request.current() || order.value !== current) return
    const failure = purchaseError(error)
    needsReload.value = failure?.status === 404 || failure?.status === 409
    if (failure?.status === 422) {
      const fieldMessages: Readonly<Record<string, string>> = {
        receipt_date_in_future: 'Дата получения не может быть в будущем.',
        receipt_whole_quantity_required: 'Введите целое количество.',
      }
      receiptFields.value = Object.fromEntries(failure.fields.map(({ field, code }) => [field, fieldMessages[code] ?? 'Проверьте это поле.']))
      receiptError.value = failure.fields.length ? 'Проверьте выделенные поля.' : 'Проверьте данные приёмки.'
    } else {
      receiptError.value = needsReload.value ? 'Заказ изменился. Откройте актуальную версию заказа.'
        : 'Не удалось подтвердить сохранение сделки. Повторите попытку.'
    }
  } finally {
    if (request.current()) operation.value = undefined
  }
}

function clearRowErrors(action: () => void) {
  errors.value = {}
  action()
}
</script>

<template>
  <section class="inside orderPage" aria-labelledby="order-title">
    <button v-if="receiptOpen" type="button" class="gb textBtn backOrders" :disabled="busy" @click="showReceipt(false)">К заказу</button>
    <NuxtLink v-else to="/orders" class="gb textBtn backOrders">К заказам</NuxtLink>
    <h1 id="order-title" ref="title" tabindex="-1">{{ receiptOpen ? 'Приёмка поставки' : 'Заказ' }}</h1>
    <p v-if="!scope" role="status">Проверяем сеанс…</p>
    <template v-else>
      <p v-if="loading" role="status">Загружаем заказ…</p>
      <p v-if="notFound" role="status">Заказ не найден или недоступен.</p>
      <div v-if="readError" class="orderActions">
        <p role="alert">{{ readError }}</p>
        <button type="button" class="gb soft" @click="load">Повторить</button>
      </div>
      <template v-if="order">
        <p v-if="!receiptOpen" role="status">{{ purchaseOrderStatus[order.status] }}</p>
        <PurchaseDraftForm
          v-if="writable"
          :key="formVersion" v-model="draft" :territories="territories ?? []"
          :territories-pending="territoriesPending" :territories-error="Boolean(territoriesError)"
          :search-products="api.searchProducts" :search-units="api.searchUnits"
          :busy="busy" :read-only="false"
          :field-errors="errors"
          @add-item="clearRowErrors(addItem)" @remove-item="key => clearRowErrors(() => removeItem(key))"
          @edit-field="field => delete errors[field]"
          @retry-territories="reloadTerritories" @submit="save()"
        >
          <p v-if="saveError" role="alert">{{ saveError }}</p>
          <p v-if="saveMessage" ref="saveNotice" role="status" tabindex="-1">{{ saveMessage }}</p>
          <div class="orderActions">
            <button type="submit" class="gb primary" :disabled="busy || needsReload">
              {{ operation === 'save' ? 'Сохраняем…' : 'Сохранить' }}
            </button>
            <button type="button" class="gb soft" :disabled="busy || needsReload" @click="save(true)">
              {{ operation === 'calculate' ? 'Рассчитываем…' : 'Рассчитать' }}
            </button>
            <button v-if="needsReload" type="button" class="gb soft" :disabled="busy" @click="load">
              Открыть актуальную версию
            </button>
          </div>
        </PurchaseDraftForm>
        <p v-if="operation === 'quote'" role="status">Обновляем ответ и смету…</p>
        <p v-if="operation === 'confirm'" role="status">Согласовываем вариант…</p>
        <p v-if="estimateError" role="alert">{{ estimateError }}</p>
        <p v-if="estimateMessage" ref="estimateNotice" role="status" tabindex="-1">{{ estimateMessage }}</p>
        <PurchaseEstimate v-if="calculation" :calculation="calculation" :labels="itemLabels"
          :selected-variant="selectedVariant" :busy="busy" :stale="needsReload" :allow-confirmation="writable"
          @item-quote="itemQuote" @shipment-quote="shipmentQuote" @offer-quote="offerQuote"
          @confirm-variant="confirmVariant" @remove-quote="updateQuote($event)" />
        <template v-if="!writable">
          <div v-if="confirmationError" class="orderActions">
            <p role="alert">{{ confirmationError }}</p>
            <button type="button" class="gb soft" :disabled="busy" @click="load">Повторить</button>
          </div>
          <template v-if="!receiptOpen">
            <section v-if="deliveryAddress || order.needed_by" class="orderDelivery" aria-labelledby="order-delivery-title">
              <h2 id="order-delivery-title">Доставка</h2>
              <p>{{ [deliveryAddress, order.needed_by && `Нужно к ${catalogDate(order.needed_by)}`].filter(Boolean).join(' · ') }}</p>
            </section>
            <PurchaseAgreedVariant v-if="confirmation" :variant="confirmation.variant" />
            <div v-if="order.status === 'awaiting_delivery' && confirmation" class="orderActions">
              <button type="button" class="gb primary" :disabled="busy || needsReload" @click="showReceipt(true)">Принять поставку</button>
              <button v-if="needsReload" type="button" class="gb soft" :disabled="busy" @click="load">Открыть актуальную версию</button>
            </div>
            <NuxtLink v-if="order.status === 'received'" :to="receivedDealId ? `/purchases/${receivedDealId}` : '/purchases'"
              class="gb soft backOrders">Открыть в истории</NuxtLink>
          </template>
          <PurchaseReceiptForm v-if="confirmation && receiptMounted" v-show="receiptOpen" :variant="confirmation.variant"
            :busy="busy" :needs-reload="needsReload" :error="receiptError" :field-errors="receiptFields"
            @back="showReceipt(false)" @submit="receive" @reload="load" @edit-field="field => delete receiptFields[field]" />
        </template>
      </template>
    </template>
  </section>
</template>

<style scoped>
.orderPage {
  display: grid;
  gap: 14px;
  max-width: 1050px;
}

.orderPage h1 {
  font-size: clamp(29px, 4cqw, 45px);
}

.backOrders {
  justify-self: start;
}

.orderActions {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
}

.orderDelivery {
  display: grid;
  gap: 12px;
  border-top: 1px solid var(--line);
  padding-block: 14px;
}

.orderDelivery h2 { font-size: 1.125rem; letter-spacing: -0.02em; }
.orderDelivery p { margin: 0; overflow-wrap: anywhere; }
</style>
