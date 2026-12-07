<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import type { components } from '../../api/generated/schema'
import { purchaseQuantity } from '../../composables/usePurchaseDraft'
import { estimateInputAmount, estimateQuoteUnit } from '../../composables/usePurchaseEstimateDisplay'

type Schema = components['schemas']
export type OfferQuoteValues = Omit<Schema['PurchaseOfferQuoteInput'], 'revision' | 'calculation_id' | 'kind'>
type SaleUnit = OfferQuoteValues['sale_unit']
type PackageUnit = Schema['QuotedPackage']['unit']
type ContentUnit = Schema['QuotedContents']['unit']
type Field = 'stock' | 'minimum' | 'weight'

const props = defineProps<{
  requestedUnit?: string
  initialSaleUnit?: string
  initialPackage?: Schema['PurchasePackage']
  quoteSaved: boolean
  busy: boolean
}>()
const emit = defineEmits<{ submit: [values: OfferQuoteValues]; remove: [] }>()

const units = {
  g: ['Грамм', 'г'], kg: ['Килограмм', 'кг'], t: ['Тонна', 'т'],
  ml: ['Миллилитр', 'мл'], l: ['Литр', 'л'], piece: ['Штука', 'шт.'],
  bag: ['Мешок', 'мешков'], pack: ['Упаковка', 'упаковок'], box: ['Коробка', 'коробок'], pallet: ['Палета', 'палет'],
} satisfies Record<SaleUnit, [string, string]>
const packageNames = { bag: 'мешка', pack: 'упаковки', box: 'коробки', pallet: 'палеты' }

function isPackage(unit: SaleUnit | ''): unit is PackageUnit {
  return Object.hasOwn(packageNames, unit)
}

const requested = estimateQuoteUnit(props.requestedUnit ?? '')
const unit = ref<SaleUnit | ''>(estimateQuoteUnit(props.initialSaleUnit ?? '') ?? requested ?? '')
const stock = ref('')
const minimum = ref('')
const contents = ref(props.initialPackage?.content.value ?? '')
const formId = useId()
const errors = ref<Partial<Record<Field, string>>>({})
const contentUnit = computed<ContentUnit>(() => {
  if (props.initialPackage?.unit === unit.value) {
    const savedUnit = estimateQuoteUnit(props.initialPackage.content.unit)
    if (savedUnit && !isPackage(savedUnit)) return savedUnit
  }
  return requested && !isPackage(requested) ? requested : 'kg'
})
const packageLabel = computed(() => {
  if (!isPackage(unit.value)) return ''
  const property = ['g', 'kg', 't'].includes(contentUnit.value) ? 'Вес' : 'Содержимое'
  return `${property} ${packageNames[unit.value]}, ${units[contentUnit.value][1]}`
})
const suffix = computed(() => unit.value ? `, ${units[unit.value][1]}` : '')

function validateAmount(input: string, field: 'stock' | 'minimum', whole: boolean) {
  const value = estimateInputAmount(input)
  if (value === undefined) {
    errors.value[field] = 'Введите число от 0, до 12 цифр до запятой и 6 после.'
  } else if (whole && /\.\d*[1-9]/.test(value)) {
    errors.value[field] = 'Для этой единицы нужно целое количество.'
  }
  return value
}

function submit() {
  const saleUnit = unit.value
  if (props.busy || !saleUnit) return
  errors.value = {}
  const packageSale = isPackage(saleUnit)
  const whole = saleUnit === 'piece' || packageSale
  const stockValue = validateAmount(stock.value, 'stock', whole)
  const minimumValue = minimum.value.trim() ? validateAmount(minimum.value, 'minimum', whole) : undefined
  const packages: Schema['QuotedPackage'][] = []
  if (packageSale && (requested !== saleUnit || contents.value.trim())) {
    const result = purchaseQuantity(contents.value, contentUnit.value === 'piece' ? 0 : 6)
    if (result.value) packages.push({ unit: saleUnit, content: { unit: contentUnit.value, value: result.value } })
    else errors.value.weight = result.error
  }
  if (Object.keys(errors.value).length) return
  emit('submit', { sale_unit: saleUnit, stock: stockValue, minimum: minimumValue, packages })
}

function changeUnit() {
  errors.value = {}
  // Quantities refer to the selected sale unit and must be entered again if it changes.
  stock.value = ''
  minimum.value = ''
  contents.value = unit.value === props.initialPackage?.unit ? props.initialPackage.content.value : ''
}
</script>

<template>
  <details class="offerQuoteEditor">
    <summary>{{ quoteSaved ? 'Изменить условия продажи' : 'Уточнить единицу' }}</summary>
    <form :aria-describedby="quoteSaved ? `${formId}-replacement` : undefined" @submit.prevent="submit">
      <fieldset :disabled="busy">
        <p v-if="quoteSaved" :id="`${formId}-replacement`" class="replacement">
          Новый ответ заменит предыдущий. Укажите остаток заново. Пустое поле минимальной партии означает, что она неизвестна.
        </p>
        <div class="termsFields">
          <label class="field">
            <span>Единица продажи</span>
            <select v-model="unit" name="unit" required @change="changeUnit">
              <option value="" disabled>Выберите единицу</option>
              <option v-for="(labels, code) in units" :key="code" :value="code">{{ labels[0] }}</option>
            </select>
          </label>
          <div class="field">
            <span :id="`${formId}-stock-label`">Доступно к заказу{{ suffix }}</span>
            <input v-model="stock" name="stock" type="text" inputmode="decimal" maxlength="19" required
              :aria-labelledby="`${formId}-stock-label`" :aria-invalid="errors.stock ? true : undefined"
              :aria-describedby="errors.stock ? `${formId}-stock-error` : undefined" @input="delete errors.stock">
            <small v-if="errors.stock" :id="`${formId}-stock-error`" role="alert">{{ errors.stock }}</small>
          </div>
          <div v-if="packageLabel" class="field">
            <span :id="`${formId}-weight-label`">{{ packageLabel }}</span>
            <input v-model="contents" name="weight" type="text" inputmode="decimal" maxlength="19" :required="requested !== unit"
              :aria-labelledby="`${formId}-weight-label`" :aria-invalid="errors.weight ? true : undefined"
              :aria-describedby="errors.weight ? `${formId}-weight-error` : undefined" @input="delete errors.weight">
            <small v-if="errors.weight" :id="`${formId}-weight-error`" role="alert">{{ errors.weight }}</small>
          </div>
          <div class="field">
            <span :id="`${formId}-minimum-label`">Минимальная партия{{ suffix }}</span>
            <input v-model="minimum" name="minimum" type="text" inputmode="decimal" maxlength="19" placeholder="0, если нет минимума"
              :aria-labelledby="`${formId}-minimum-label`" :aria-invalid="errors.minimum ? true : undefined"
              :aria-describedby="errors.minimum ? `${formId}-minimum-error` : undefined" @input="delete errors.minimum">
            <small v-if="errors.minimum" :id="`${formId}-minimum-error`" role="alert">{{ errors.minimum }}</small>
          </div>
        </div>
        <div class="offerQuoteActions">
          <button type="submit" class="gb soft">{{ quoteSaved ? 'Заменить условия' : 'Сохранить условия' }}</button>
          <button v-if="quoteSaved" type="button" class="gb textBtn" @click="emit('remove')">Удалить ответ</button>
        </div>
      </fieldset>
    </form>
  </details>
</template>

<style scoped>
.offerQuoteEditor { margin-block: 4px; }
summary { cursor: pointer; color: var(--accent); min-height: 34px; padding-block: 6px; }
.termsFields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(150px, 100%), 1fr)); gap: 10px; }
.offerQuoteActions { display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px; margin-block-start: 10px; }
.replacement { margin-block-end: 8px; }
[aria-invalid='true'] { border-color: currentColor; }
</style>
