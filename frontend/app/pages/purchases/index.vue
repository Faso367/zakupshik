<script setup lang="ts">
import { useHead } from '#app'
import { nextTick, ref, watch } from 'vue'
import { usePurchaseApi, type PurchaseDeal } from '../../composables/usePurchaseApi'
import { estimateMoney } from '../../composables/usePurchaseEstimateDisplay'
import { usePurchaseScope } from '../../composables/usePurchaseScope'
import { catalogDate } from '../../utils/catalogDisplay'

definePageMeta({ middleware: 'auth' })
useHead({ title: 'История закупок — Маршрут закупок' })

const api = usePurchaseApi()
const { scope, capture } = usePurchaseScope()
const deals = ref<PurchaseDeal[]>([])
const heading = ref<HTMLHeadingElement>()
const offset = ref(0)
const hasMore = ref(false)
const pending = ref(false)
const listError = ref('')

watch(scope, (owner) => {
  deals.value = []
  offset.value = 0
  hasMore.value = false
  pending.value = false
  listError.value = ''
  if (owner) void load()
}, { immediate: true, flush: 'sync' })

async function load() {
  const request = capture()
  if (!request || pending.value) return
  const start = offset.value
  pending.value = true
  listError.value = ''
  try {
    const page = await api.deals(start, request.signal)
    if (!request.current()) return
    const known = new Set(deals.value.map(deal => deal.id))
    deals.value.push(...page.items.filter(deal => !known.has(deal.id)))
    hasMore.value = page.has_more
    offset.value = page.offset + page.items.length
  } catch (error) {
    request.handleSessionError(error)
    if (request.current()) listError.value = 'Не удалось загрузить историю закупок.'
  } finally {
    if (request.current()) pending.value = false
  }
  if (start === 0) {
    await nextTick()
    if (request.current()) heading.value?.focus({ preventScroll: true })
  }
}
</script>

<template>
  <section class="inside historyPage" aria-labelledby="history-title">
    <h1 id="history-title" ref="heading" tabindex="-1">История закупок</h1>
    <p v-if="!scope" role="status">Проверяем сеанс…</p>
    <div v-else class="historyBody" :aria-busy="pending">
      <p v-if="pending" role="status">Загружаем сделки…</p>
      <p v-else-if="!deals.length && !listError">Сделок пока нет.</p>
      <ul v-if="deals.length" class="deals">
        <li v-for="deal in deals" :key="deal.id">
          <NuxtLink :to="`/purchases/${deal.id}`" class="deal">
            <span>Сделка {{ deal.id.slice(0, 8) }} · {{ catalogDate(deal.received_on) }}</span>
            <strong>{{ estimateMoney(deal.total) }}</strong>
          </NuxtLink>
        </li>
      </ul>
      <div v-if="listError">
        <p role="alert">{{ listError }}</p>
        <button type="button" class="gb soft" @click="load">Повторить</button>
      </div>
      <button v-else-if="hasMore" type="button" class="gb soft more" :disabled="pending" @click="load">Показать ещё</button>
    </div>
  </section>
</template>

<style scoped>
.historyPage, .historyBody, .deals { display: grid; gap: 8px; min-width: 0; }
.historyPage { max-width: 1050px; }
.historyPage h1 { font-size: clamp(29px, 4cqw, 45px); }
.deals { margin: 0; padding: 0; list-style: none; }
.deal {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  min-height: 44px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
  padding: 8px 12px;
  color: var(--ink);
  overflow-wrap: anywhere;
}
.deal strong { text-align: end; font-variant-numeric: tabular-nums; }
.more { justify-self: start; }
</style>
