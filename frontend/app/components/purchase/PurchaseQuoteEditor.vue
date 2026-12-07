<script setup lang="ts">
import { ref, useId } from 'vue'
import { estimateInputAmount, estimateUnit } from '../../composables/usePurchaseEstimateDisplay'

export interface QuoteValues {
  amount: string
  vat: 'unknown' | 'included' | 'excluded' | 'exempt'
  vatRate?: string
  answeredOn?: string
  arrivesBy?: string
  external?: boolean
  coverageConfirmed?: boolean
}

const props = defineProps<{
  label: string
  unit: string
  shipment?: boolean
  quoteSaved: boolean
  initial?: QuoteValues
  busy: boolean
}>()
const emit = defineEmits<{ submit: [values: QuoteValues]; remove: [] }>()
const formId = useId()
const amount = ref(props.initial?.amount ?? '')
const vat = ref<QuoteValues['vat']>(props.initial?.vat ?? 'unknown')
const vatRate = ref(props.initial?.vatRate ?? '')
const arrivesBy = ref(props.initial?.arrivesBy ?? '')
const external = ref(props.initial?.external ?? false)
const coverageConfirmed = ref(props.initial?.coverageConfirmed ?? false)
const error = ref('')

function submit() {
  if (props.busy) return
  const value = estimateInputAmount(amount.value)
  const rate = vat.value === 'excluded' ? estimateInputAmount(vatRate.value)
    : vat.value === 'included' && props.initial?.vat === 'included' ? props.initial.vatRate : undefined
  if (value === undefined) {
    error.value = 'Введите сумму в рублях. Допустимо до 6 знаков после запятой.'
    return
  }
  if (vat.value === 'excluded' && (rate === undefined || !/^(?:[0-9]{1,2}(?:\.\d{1,6})?|100(?:\.0{1,6})?)$/.test(rate))) {
    error.value = 'Укажите ставку НДС от 0 до 100 %.'
    return
  }
  error.value = ''
  emit('submit', {
    amount: value,
    vat: vat.value,
    vatRate: rate,
    answeredOn: props.initial?.answeredOn,
    arrivesBy: arrivesBy.value || undefined,
    external: external.value,
    coverageConfirmed: coverageConfirmed.value,
  })
}
</script>

<template>
  <details class="quoteEditor">
    <summary>{{ label }}</summary>
    <form :aria-describedby="error ? `${formId}-error` : undefined" @submit.prevent="submit">
      <fieldset :disabled="busy">
        <label>
          {{ shipment ? 'Стоимость доставки, ₽ за рейс' : `Цена, ₽/${estimateUnit(unit)}` }}
          <input v-model="amount" type="text" inputmode="decimal" maxlength="19" required @input="error = ''">
        </label>
        <label>
          <span :id="`${formId}-vat`">НДС</span>
          <select v-model="vat" :aria-labelledby="`${formId}-vat`" @change="error = ''">
            <option value="unknown">Уточняется</option>
            <option value="included">Включён в сумму</option>
            <option value="excluded">Начисляется отдельно</option>
            <option value="exempt">Без НДС</option>
          </select>
        </label>
        <label v-if="vat === 'excluded'">Ставка НДС, %
          <input v-model="vatRate" type="text" inputmode="decimal" maxlength="9" required @input="error = ''">
        </label>
        <template v-if="shipment">
          <label>Обещанная дата доставки <input v-model="arrivesBy" type="date"></label>
          <label class="quoteCheck"><input v-model="coverageConfirmed" type="checkbox"> Доставка по адресу подтверждена</label>
          <label class="quoteCheck"><input v-model="external" type="checkbox"> Внешняя доставка</label>
        </template>
        <p v-if="error" :id="`${formId}-error`" role="alert">{{ error }}</p>
        <div class="quoteActions">
          <button type="submit" class="gb soft">Сохранить ответ</button>
          <button v-if="quoteSaved" type="button" class="gb textBtn" @click="emit('remove')">Удалить ответ</button>
        </div>
      </fieldset>
    </form>
  </details>
</template>

<style scoped>
.quoteEditor { margin-block: 4px; }
summary { cursor: pointer; color: var(--accent); min-height: 34px; padding-block: 6px; }
fieldset { display: grid; gap: 8px; border: 0; padding: 4px 0; margin: 0; min-width: 0; }
label { display: grid; gap: 4px; }
input:not([type='checkbox']), select {
  color: var(--ink);
  font: inherit;
  min-width: 0;
  width: min(100%, 290px);
  padding: 6px 8px;
  min-height: 38px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface);
}
.quoteCheck, .quoteActions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
</style>
