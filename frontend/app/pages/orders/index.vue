<script setup lang="ts">
import { navigateTo, useHead } from '#app'
import { ref, watch } from 'vue'
import { purchaseError, purchaseOrderStatus, usePurchaseApi, type PurchaseOrderSummary } from '../../composables/usePurchaseApi'
import { usePurchaseScope } from '../../composables/usePurchaseScope'

definePageMeta({ middleware: 'auth' })
useHead({ title: 'Заказы — Маршрут закупок' })

const api = usePurchaseApi()
const { scope, capture } = usePurchaseScope()
const orders = ref<PurchaseOrderSummary[]>([])
const offset = ref(0)
const hasMore = ref(false)
const pending = ref(false)
const creating = ref(false)
const listError = ref('')
const createError = ref('')
const updatedDate = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium', timeStyle: 'short' })
let requestKey: string | undefined

watch(scope, (owner) => {
  orders.value = []
  offset.value = 0
  hasMore.value = false
  pending.value = false
  creating.value = false
  listError.value = ''
  createError.value = ''
  requestKey = undefined
  if (owner) void load()
}, { immediate: true, flush: 'sync' })

async function load() {
  const request = capture()
  if (!request || pending.value) return
  const start = offset.value
  pending.value = true
  listError.value = ''
  try {
    const page = await api.list(start, request.signal)
    if (!request.current()) return
    const known = new Set(orders.value.map(order => order.id))
    orders.value.push(...page.items.filter(order => !known.has(order.id)))
    hasMore.value = page.has_more
    offset.value = page.offset + page.items.length
  } catch (error) {
    request.handleSessionError(error)
    if (request.current()) listError.value = 'Не удалось загрузить заказы.'
  } finally {
    if (request.current()) pending.value = false
  }
}

async function create() {
  const request = capture()
  if (!request || creating.value) return
  requestKey ??= crypto.randomUUID()
  creating.value = true
  createError.value = ''
  try {
    const order = await api.create(requestKey, request.signal)
    if (request.current()) await navigateTo(`/orders/${order.id}`)
  } catch (error) {
    request.handleSessionError(error)
    if (request.current()) {
      createError.value = purchaseError(error)?.code === 'invalid_csrf'
        ? 'Сеанс проверяется. Повторите создание заказа.'
        : 'Не удалось подтвердить создание заказа. Повторите попытку.'
    }
  } finally {
    if (request.current()) creating.value = false
  }
}
</script>

<template>
  <section class="inside orderPage" aria-labelledby="orders-title">
    <div class="orderHeading">
      <h1 id="orders-title">Заказы</h1>
      <button v-if="scope" type="button" class="gb primary" :disabled="creating" @click="create">
        {{ creating ? 'Создаём…' : 'Новый заказ' }}
      </button>
    </div>
    <template v-if="scope">
      <p v-if="createError" role="alert">{{ createError }}</p>
      <div :aria-busy="pending">
        <p v-if="pending" role="status">Загружаем заказы…</p>
        <p v-else-if="!orders.length && !listError">Пока нет заказов.</p>
        <ul v-if="orders.length" class="orders">
          <li v-for="order in orders" :key="order.id" class="order">
            <NuxtLink :to="`/orders/${order.id}`">Заказ {{ order.id.slice(0, 8) }}</NuxtLink>
            <span>{{ purchaseOrderStatus[order.status] }}</span>
            <small>Позиций: {{ order.item_count }} · {{ updatedDate.format(new Date(order.updated_at)) }}</small>
          </li>
        </ul>
        <div v-if="listError" class="orderRetry">
          <p role="alert">{{ listError }}</p>
          <button type="button" class="gb soft" @click="load">Повторить</button>
        </div>
        <button v-else-if="hasMore" type="button" class="gb soft" :disabled="pending" @click="load">
          Показать ещё
        </button>
      </div>
    </template>
    <p v-else role="status">Проверяем сеанс…</p>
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

.orderHeading,
.orderRetry {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.orders {
  display: grid;
  gap: 8px;
  margin: 0 0 12px;
  padding: 0;
  list-style: none;
}

.order {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 12px;
  border-bottom: 1px solid var(--line);
  padding-block: 10px;
}
</style>
