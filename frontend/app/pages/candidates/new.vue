<script setup lang="ts">
import { nextTick, onScopeDispose, ref, shallowRef, computed, useId, watch } from 'vue'
import { useHead, useRoute, useRouter } from '#app'
import CategoryDialog from '../../components/community/CategoryDialog.vue'
import { useCommunity } from '../../composables/useCommunity'
import { useSelection } from '../../composables/useSelection'
import { useSession } from '../../composables/useSession'
import {
  candidateBody, communityErrorMessage, communityFieldError, communityFields, type CategoryResponse, type TerritoryResponse,
} from '../../utils/communityForms'
import { sessionReturnTo } from '../../utils/sessionReturn'

definePageMeta({ middleware: 'auth' })
useHead({ title: 'Добавить кандидата — Маршрут закупок' })

const route = useRoute()
const router = useRouter()
const community = useCommunity()
const { load: loadSelection } = useSelection()
const { authorKey, changing } = useSession()
const request = new AbortController()
onScopeDispose(() => request.abort())

const id = useId()
const categories = shallowRef<CategoryResponse[]>([])
const territories = shallowRef<TerritoryResponse[]>([])
const categoryId = ref(typeof route.query.category_id === 'string' ? route.query.category_id : '')
const categoryDialogOpen = ref(false)
const categoriesError = ref('')
const territoriesError = ref('')
const pending = ref(false)
const error = shallowRef<unknown>()
const pickup = ref('')
const freeValue = ref<number | string>('')
const draftVersion = ref(0)
let draft = new AbortController()
const back = computed(() => route.query.returnTo ? sessionReturnTo(route.query.returnTo) : '/selection')
const deliveryTextFields = [
  { name: 'dispatch_location', label: 'Откуда отгружают', placeholder: 'Город или адрес склада' },
  { name: 'tariff_text', label: 'Стоимость доставки', placeholder: 'Например, 1 500 ₽ за рейс' },
  { name: 'lead_time', label: 'Срок доставки', placeholder: 'Например, до 2 дней после оплаты' },
  { name: 'schedule', label: 'График доставки', placeholder: 'Например, по будням' },
]
const fieldNames = [
  'name', 'category_id', 'contact', 'source_url', 'territory_codes', 'method',
  ...deliveryTextFields.map(field => field.name), 'free_value', 'free_unit',
  'qualification', 'pickup_available', 'pickup_info',
]
const fields = computed(() => communityFields(id, error.value, {
  value: 'free_value', unit: 'free_unit', text: 'lead_time', delivery: 'pickup_info',
}))
const invalidFields = computed(() => fieldNames.filter(field => fields.value.message(field)))

watch(authorKey, (author, previous) => {
  if (previous === undefined || author === previous) return
  draft.abort()
  draft = new AbortController()
  draftVersion.value++
  categoryId.value = ''
  pickup.value = ''
  freeValue.value = ''
  categoryDialogOpen.value = false
  pending.value = false
  error.value = undefined
}, { flush: 'sync' })

async function loadCategories() {
  categoriesError.value = ''
  try {
    const result = await community.categories(request.signal)
    if (!request.signal.aborted) {
      const byId = new Map([...categories.value, ...result].map(category => [category.id, category]))
      categories.value = [...byId.values()]
    }
  } catch {
    if (!request.signal.aborted) categoriesError.value = 'Не удалось загрузить категории.'
  }
}

async function loadTerritories() {
  territoriesError.value = ''
  try {
    const result = await community.territories(request.signal)
    if (!request.signal.aborted) territories.value = result.filter(territory => territory.code !== 'any')
  } catch {
    if (!request.signal.aborted) territoriesError.value = 'Не удалось загрузить территории.'
  }
}

void loadCategories()
void loadTerritories()

function selectCategory(category: CategoryResponse) {
  if (!categories.value.some(item => item.id === category.id)) categories.value = [...categories.value, category]
  categoryId.value = category.id
  error.value = undefined
}

async function submit(event: SubmitEvent) {
  if (pending.value || changing.value || !(event.currentTarget instanceof HTMLFormElement)) return
  const form = event.currentTarget
  const signal = AbortSignal.any([request.signal, draft.signal])
  pending.value = true
  error.value = undefined
  try {
    const threshold = form.elements.namedItem('free_value')
    if (threshold instanceof HTMLInputElement && threshold.validity.badInput) {
      throw communityFieldError('free_value', 'Введите неотрицательный порог бесплатной доставки.')
    }
    const body = candidateBody(new FormData(form))
    const result = await community.createCandidate(body, signal)
    if (signal.aborted) return
    void loadSelection()
    await router.push({
      path: `/suppliers/${result.supplier.id}`,
      query: { offer_id: result.offer.id, from: 'selection' },
    })
  } catch (failure) {
    if (signal.aborted) return
    error.value = failure
  } finally {
    if (!signal.aborted) pending.value = false
  }

  if (!error.value) return
  await nextTick()
  if (signal.aborted) return
  const first = invalidFields.value[0]
  const target = first
    ? document.getElementById(fields.value.attributes(first).id)
    : document.getElementById(`${id}-error`)
  const details = target?.closest('details')
  if (details) details.open = true
  target?.focus()
}
</script>

<template>
  <div class="inside entryPage">
    <NuxtLink :to="back" class="gb textBtn"><span class="ic ic-arrow-left" aria-hidden="true" /> К списку</NuxtLink>
    <h1>Добавить кандидата</h1>
    <form :key="draftVersion" novalidate :aria-busy="pending" @submit.prevent="submit">
      <label class="field">
        <span :id="fields.labelId('name')">Название поставщика</span>
        <input name="name" maxlength="160" required :readonly="pending" v-bind="fields.attributes('name', true)">
        <small v-if="fields.message('name')" :id="fields.errorId('name')">{{ fields.message('name') }}</small>
      </label>
      <label class="field">
        <span :id="fields.labelId('category_id')">Категория товара</span>
        <select v-model="categoryId" name="category_id" required :disabled="pending" v-bind="fields.attributes('category_id', true)">
          <option value="">Выберите категорию</option>
          <option v-for="category in categories" :key="category.id" :value="category.id">{{ category.name }}</option>
        </select>
        <small v-if="fields.message('category_id')" :id="fields.errorId('category_id')">{{ fields.message('category_id') }}</small>
      </label>
      <div v-if="categoriesError" class="entryError" role="alert">
        {{ categoriesError }}
        <button type="button" class="gb soft" @click="loadCategories">Повторить</button>
      </div>
      <div>
        <button type="button" class="gb soft" aria-haspopup="dialog" :disabled="pending" @click="categoryDialogOpen = true">
          Добавить категорию
        </button>
      </div>
      <label class="field">
        <span :id="fields.labelId('contact')">Контакт для связи <small>по желанию</small></span>
        <input name="contact" maxlength="600" placeholder="Телефон или рабочая почта"
          :readonly="pending" v-bind="fields.attributes('contact', true)">
        <small v-if="fields.message('contact')" :id="fields.errorId('contact')">{{ fields.message('contact') }}</small>
      </label>
      <label class="field">
        <span :id="fields.labelId('source_url')">Ссылка на источник <small>по желанию</small></span>
        <input name="source_url" type="url" maxlength="2083" placeholder="https://"
          :readonly="pending" v-bind="fields.attributes('source_url', true)">
        <small v-if="fields.message('source_url')" :id="fields.errorId('source_url')">{{ fields.message('source_url') }}</small>
      </label>
      <details class="entryDelivery">
        <summary>Условия доставки <small>по желанию</small></summary>
        <div class="deliveryInputs">
          <label class="field">
            <span :id="fields.labelId('territory_codes')">Куда доставляют</span>
            <select name="territory_codes" :disabled="pending" v-bind="fields.attributes('territory_codes', true)">
              <option value="">Не указано</option>
              <option v-for="territory in territories" :key="territory.code" :value="territory.code">
                {{ territory.name }}
              </option>
            </select>
            <small v-if="fields.message('territory_codes')" :id="fields.errorId('territory_codes')">{{ fields.message('territory_codes') }}</small>
          </label>
          <div v-if="territoriesError" class="entryError" role="alert">
            {{ territoriesError }}
            <button type="button" class="gb soft" @click="loadTerritories">Повторить</button>
          </div>
          <label class="field">
            <span :id="fields.labelId('method')">Способ доставки</span>
            <select name="method" :disabled="pending" v-bind="fields.attributes('method', true)">
              <option value="">Не указано</option>
              <option value="supplier">Доставка поставщиком</option>
              <option value="carrier">Транспортная компания</option>
            </select>
            <small v-if="fields.message('method')" :id="fields.errorId('method')">{{ fields.message('method') }}</small>
          </label>
          <label v-for="field in deliveryTextFields" :key="field.name" class="field">
            <span :id="fields.labelId(field.name)">{{ field.label }}</span>
            <input :name="field.name" maxlength="600" :placeholder="field.placeholder"
              :readonly="pending" v-bind="fields.attributes(field.name, true)">
            <small v-if="fields.message(field.name)" :id="fields.errorId(field.name)">{{ fields.message(field.name) }}</small>
          </label>
          <fieldset class="freeEntry">
            <legend>Бесплатная доставка от</legend>
            <div>
              <input v-model="freeValue" name="free_value" type="number" step="any" min="0"
                aria-label="Порог бесплатной доставки" :readonly="pending" v-bind="fields.attributes('free_value')">
              <select name="free_unit" aria-label="Единица порога" :disabled="pending" v-bind="fields.attributes('free_unit')">
                <option value="RUB">₽</option>
                <option value="kg">кг</option>
                <option value="t">т</option>
              </select>
            </div>
            <small v-for="field in ['free_value', 'free_unit']" :id="fields.errorId(field)" :key="field">{{ fields.message(field) }}</small>
          </fieldset>
          <label class="field">
            <span :id="fields.labelId('qualification')">Условие бесплатной доставки</span>
            <input name="qualification" maxlength="600" placeholder="Например, в пределах города"
              :disabled="freeValue === '' || pending" v-bind="fields.attributes('qualification', true)">
            <small v-if="fields.message('qualification')" :id="fields.errorId('qualification')">{{ fields.message('qualification') }}</small>
          </label>
          <label class="field">
            <span :id="fields.labelId('pickup_available')">Самовывоз</span>
            <select v-model="pickup" name="pickup_available" :disabled="pending" v-bind="fields.attributes('pickup_available', true)">
              <option value="">Не указано</option>
              <option value="yes">Есть</option>
              <option value="no">Нет</option>
            </select>
            <small v-if="fields.message('pickup_available')" :id="fields.errorId('pickup_available')">{{ fields.message('pickup_available') }}</small>
          </label>
          <label class="field">
            <span :id="fields.labelId('pickup_info')">Условия самовывоза</span>
            <input name="pickup_info" maxlength="600" placeholder="Адрес или часы выдачи"
              :disabled="pickup !== 'yes' || pending" v-bind="fields.attributes('pickup_info', true)">
            <small v-if="fields.message('pickup_info')" :id="fields.errorId('pickup_info')">{{ fields.message('pickup_info') }}</small>
          </label>
        </div>
      </details>
      <p v-if="error" :id="`${id}-error`" class="entryError" role="alert" tabindex="-1">
        {{ communityErrorMessage(error, 'Не удалось добавить кандидата. Повторите попытку.') }}
      </p>
      <footer>
        <button type="submit" class="gb primary" :disabled="pending || changing">
          {{ pending ? 'Добавляем…' : 'Добавить в подборку' }}
        </button>
        <NuxtLink :to="back" class="gb textBtn">Отмена</NuxtLink>
      </footer>
    </form>
    <CategoryDialog v-model:open="categoryDialogOpen" :categories="categories" @selected="selectCategory" />
  </div>
</template>
