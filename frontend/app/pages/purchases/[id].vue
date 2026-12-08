<script setup lang="ts">
import { navigateTo, useHead, useRoute } from '#app'
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { purchaseError, usePurchaseApi, type PurchaseDeal } from '../../composables/usePurchaseApi'
import { estimateAmount, estimateMoney, estimateQuantity, estimateUnit } from '../../composables/usePurchaseEstimateDisplay'
import { usePurchaseScope } from '../../composables/usePurchaseScope'
import { catalogDate } from '../../utils/catalogDisplay'

definePageMeta({ middleware: 'auth' })
useHead({ title: 'Сделка — Маршрут закупок' })

const route = useRoute()
const id = computed(() => String(route.params.id))
const { scope, capture } = usePurchaseScope(() => id.value)
const api = usePurchaseApi()
const heading = ref<HTMLHeadingElement>()
const deal = shallowRef<PurchaseDeal>()
const pending = ref(false)
const notFound = ref(false)
const repeating = ref(false)
const readError = ref('')
const repeatError = ref('')
let requestKey: string | undefined

watch(scope, (owner) => {
  deal.value = undefined
  pending.value = false
  notFound.value = false
  repeating.value = false
  readError.value = ''
  repeatError.value = ''
  requestKey = undefined
  if (owner) void load()
}, { immediate: true, flush: 'sync' })

async function load() {
  const request = capture()
  if (!request || pending.value) return
  const dealId = id.value
  notFound.value = !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(dealId)
  if (notFound.value) return
  pending.value = true
  readError.value = ''
  try {
    const value = await api.getDeal(dealId, request.signal)
    if (request.current()) deal.value = value
  } catch (error) {
    request.handleSessionError(error)
    if (!request.current()) return
    if (purchaseError(error)?.status === 404) notFound.value = true
    else readError.value = 'Не удалось загрузить сделку.'
  } finally {
    if (request.current()) pending.value = false
  }
  await nextTick()
  if (request.current()) heading.value?.focus({ preventScroll: true })
}

async function repeat() {
  const request = capture()
  const current = deal.value
  if (!request || !current || repeating.value) return
  requestKey ??= crypto.randomUUID()
  repeatError.value = ''
  repeating.value = true
  try {
    const order = await api.repeat(current.id, requestKey, request.signal)
    if (request.current() && deal.value === current) await navigateTo(`/orders/${order.id}`)
  } catch (error) {
    request.handleSessionError(error)
    if (!request.current()) return
    if (purchaseError(error)?.status === 404) {
      deal.value = undefined
      notFound.value = true
    } else {
      repeatError.value = 'Не удалось подтвердить создание заказа. Повторите попытку.'
    }
  } finally {
    if (request.current()) repeating.value = false
  }
}
</script>

<template>
  <section class="inside historyPage" aria-labelledby="deal-title">
    <NuxtLink to="/purchases" class="gb textBtn historyLink">К истории</NuxtLink>
    <h1 id="deal-title" ref="heading" tabindex="-1">{{ deal ? `Сделка ${deal.id.slice(0, 8)}` : 'Сделка' }}</h1>
    <p v-if="!scope" role="status">Проверяем сеанс…</p>
    <p v-else-if="pending" role="status">Загружаем сделку…</p>
    <p v-else-if="notFound" role="status">Сделка не найдена или недоступна.</p>
    <div v-else-if="readError">
      <p role="alert">{{ readError }}</p>
      <button type="button" class="gb soft" @click="load">Повторить</button>
    </div>
    <template v-else-if="deal">
      <p>Получено {{ catalogDate(deal.received_on) }}<template v-if="deal.destination.address"> · {{ deal.destination.address }}</template></p>
      <section class="dealSection" aria-labelledby="deal-items">
        <h2 id="deal-items">Позиции поставки</h2>
        <table class="dealLines" aria-label="Фактические цены">
          <thead><tr><th scope="col">Товар</th><th scope="col">За единицу</th><th scope="col">Сумма</th></tr></thead>
          <tbody>
            <tr v-for="row in deal.allocations" :key="row.allocation_id">
              <th scope="row">
                {{ row.labels.product_name || 'Товар' }}
                <small>{{ estimateQuantity(row.quantity, row.unit) }} · {{ row.labels.supplier_name }}</small>
                <small v-if="row.labels.warehouse">{{ row.labels.warehouse }}</small>
              </th>
              <td>{{ estimateAmount(row.unit_price, deal.total.currency) }}/{{ estimateUnit(row.price_unit) }}</td>
              <td>{{ estimateMoney(row.line_total) }}</td>
            </tr>
          </tbody>
        </table>
      </section>
      <section class="dealSection" aria-labelledby="deal-delivery">
        <h2 id="deal-delivery">Доставка</h2>
        <ul class="dealShipments">
          <li v-for="shipment in deal.shipments" :key="shipment.shipment_id">
            <span>{{ [shipment.supplier_name, shipment.warehouse].filter(Boolean).join(' · ') }}</span>
            <strong>{{ estimateMoney(shipment.cost) }}</strong>
          </li>
        </ul>
      </section>
      <p class="dealTotal">Фактический итог с НДС · <output aria-label="Фактический итог с НДС">{{ estimateMoney(deal.total) }}</output></p>
      <p v-if="repeatError" role="alert">{{ repeatError }}</p>
      <div class="dealActions">
        <button type="button" class="gb primary" :disabled="repeating" @click="repeat">
          {{ repeating ? 'Создаём…' : 'Повторить заказ' }}
        </button>
        <NuxtLink :to="`/orders/${deal.order_id}`" class="gb textBtn">К заказу</NuxtLink>
      </div>
    </template>
  </section>
</template>

<style scoped>
.historyPage, .dealSection { display: grid; gap: 14px; min-width: 0; }
.historyPage { max-width: 1050px; }
.historyPage h1 { font-size: clamp(29px, 4cqw, 45px); }
.historyLink { justify-self: start; }
.dealSection { border-top: 1px solid var(--line); padding-block: 14px; }
.dealSection h2 { font-size: 1.125rem; letter-spacing: -0.02em; }
.dealLines { width: 100%; border-collapse: collapse; table-layout: fixed; }
.dealLines tr { border-bottom: 1px solid var(--line); }
.dealLines :is(th, td) { padding: 6px 0 5px 6px; vertical-align: top; text-align: end; overflow-wrap: anywhere; }
.dealLines th:first-child { padding-left: 0; width: 47%; text-align: start; }
.dealLines tbody th { font-weight: 500; }
.dealLines td, .dealTotal output { font-variant-numeric: tabular-nums; }
.dealLines small { display: block; color: var(--muted); }
.dealShipments { display: grid; gap: 8px; padding: 0; margin: 0; list-style: none; }
.dealShipments li { display: flex; justify-content: space-between; gap: 8px; overflow-wrap: anywhere; }
.dealShipments strong { text-align: end; }
.dealTotal { font-weight: 685; margin: 0; }
.dealActions { display: flex; flex-wrap: wrap; gap: 8px; }
</style>
