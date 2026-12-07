<script setup lang="ts">
import type { RefreshJob } from '../../composables/useRefresh'
import { catalogLink } from '../../utils/catalogDisplay'
import { refreshDate, refreshFactLabels, refreshFactStatuses, refreshSourceError, refreshValue } from '../../utils/refreshDisplay'
import RefreshEvidence from './RefreshEvidence.vue'

defineProps<{
  job: RefreshJob
  offerLabels?: Readonly<Record<string, string>>
}>()
</script>

<template>
  <details v-if="job.finished_at || job.sources.length || job.fact_outcomes?.length" class="refresh-results">
    <summary>Результаты по источникам и условиям</summary>
    <p v-if="job.last_success_at">
      Последняя успешная проверка источника
      <time :datetime="job.last_success_at">{{ refreshDate(job.last_success_at) }}</time>
    </p>

    <h3>Источники</h3>
    <ul v-if="job.sources.length">
      <li v-for="(source, index) in job.sources" :key="index">
        <a v-if="catalogLink(source.url)" class="source" :href="catalogLink(source.url)">{{ source.url }}</a>
        <span v-else>{{ source.url }}</span>
        <div>{{ source.status === 'succeeded' ? 'Проверено' : 'Сбой проверки' }}</div>
        <div v-if="source.error">
          {{ refreshSourceError(source.error.code) }}<span v-if="source.error.http_status"> (HTTP {{ source.error.http_status }})</span>
        </div>
        <div v-if="source.last_success_at">
          Последняя успешная проверка
          <time :datetime="source.last_success_at">{{ refreshDate(source.last_success_at) }}</time>
        </div>
        <div v-else>Успешных проверок пока нет</div>
      </li>
    </ul>
    <p v-else>Сведений о проверенных страницах пока нет.</p>

    <h3>Условия по предложениям</h3>
    <ul v-if="job.fact_outcomes?.length">
      <li v-for="(fact, index) in job.fact_outcomes" :key="index">
        <strong>{{ refreshFactLabels[fact.kind] ?? fact.kind }}</strong>
        <div>{{ offerLabels?.[fact.offer_id] || `Предложение ${fact.offer_id}` }}</div>
        <div>{{ refreshFactStatuses[fact.status] }}</div>
        <div>
          Проверенная страница
          <a v-if="catalogLink(fact.url)" class="source" :href="catalogLink(fact.url)">{{ fact.url }}</a>
          <span v-else>{{ fact.url }}</span>
        </div>
        <div v-if="fact.current_value != null">
          {{ fact.status === 'stale' ? 'Сохранённое значение' : 'Значение' }} · {{ refreshValue(fact.current_value, fact.kind) }}
        </div>
        <div v-if="fact.last_confirmed_at">
          Дата подтверждения <time :datetime="fact.last_confirmed_at">{{ refreshDate(fact.last_confirmed_at) }}</time>
        </div>
        <RefreshEvidence v-if="fact.evidence" :evidence="fact.evidence" :page-url="fact.url"
          :confirmed-at="fact.last_confirmed_at" />
        <template v-if="fact.previous">
          <div>Прежнее значение · {{ refreshValue(fact.previous.value, fact.kind) }}</div>
          <div>
            Прежняя дата подтверждения
            <time :datetime="fact.previous.last_confirmed_at">{{ refreshDate(fact.previous.last_confirmed_at) }}</time>
          </div>
          <RefreshEvidence v-if="fact.previous.evidence" :evidence="fact.previous.evidence" :page-url="fact.url"
            :confirmed-at="fact.previous.last_confirmed_at" />
        </template>
        <ul v-if="fact.disputed?.claims.length" aria-label="Расхождения в источниках">
          <li v-for="(claim, claimIndex) in fact.disputed.claims" :key="claimIndex">
            {{ refreshValue(claim.value, fact.kind) }}
            <RefreshEvidence :evidence="claim.evidence" />
          </li>
        </ul>
      </li>
    </ul>
    <p v-else>Отдельных результатов по условиям пока нет.</p>
  </details>
</template>

<style scoped>
.refresh-results {
  overflow-wrap: anywhere;
}

.refresh-results summary {
  cursor: pointer;
}

.refresh-results li + li {
  margin-block-start: .65rem;
}
</style>
