<script setup>
import { computed, ref, watch } from 'vue'
import { ArrowLeft } from '@lucide/vue'
import { getDetails, getAmenities, request } from './api'
import { price, useCatalog } from './catalog'
import { day, money } from './shared'
import ChoiceButton from './ChoiceButton.vue'
import ListingPhoto from './ListingPhoto.vue'

const catalog = useCatalog()
const trip = computed(() => catalog.trip || catalog.filters)
const rows = ref({})
const amenities = ref([])
const retry = ref(0)
const differences = ref(false)
const unavailable = ref(false)
watch([() => catalog.selection.map(item => item.id), retry], async ([ids], _, cleanup) => {
    const controller = new AbortController()
    const { signal } = controller
    cleanup(() => controller.abort())
    rows.value = {}
    unavailable.value = false
    if (!ids.length) return
    const { start_date, end_date, rental_type } = trip.value
    const query = new URLSearchParams({ start_date, end_date, rental_type })
    const directory = getAmenities().then(result => {
        if (!signal.aborted) amenities.value = result.items
    }).catch(() => { if (!signal.aborted) unavailable.value = true })
    await Promise.all(ids.map(async id => {
        try {
            const item = await getDetails(id, signal)
            const tariff = price(item, rental_type)
            const quote = start_date && tariff
                ? await request('listings/' + id + '/availability?' + query, { signal }) : null
            if (signal.aborted) return
            catalog.details[id] = item
            rows.value[id] = { item, tariff, total: quote?.total_price }
        } catch (reason) {
            if (!signal.aborted) rows.value[id] = { error: reason.status === 404 ? 'Объявление недоступно' : reason.message }
        }
    }))
    await directory
}, { immediate: true })
const codes = computed(() => amenities.value.filter(a =>
    Object.values(rows.value).some(row => row.item?.amenity_codes?.includes(a.code))))
const visibleCodes = computed(() => differences.value && catalog.selection.length > 1
    ? codes.value.filter(a => Object.values(rows.value).some(row =>
        row.item && !row.item.amenity_codes?.includes(a.code)))
    : codes.value)
</script>
<template>
    <section class="stack">
        <RouterLink to="/" class="back"><ArrowLeft />К поиску</RouterLink>
        <h1>Мой <em>выбор</em></h1>
        <p v-if="!catalog.selection.length">Отметьте закладкой до трёх квартир в каталоге.</p>
        <template v-else>
            <p v-if="trip.start_date">{{ day(trip.start_date) }} — {{ day(trip.end_date) }} · Предварительные суммы</p>
            <p v-else>Без дат показан только тариф. Выберите период в поиске или в объявлении.</p>
            <div v-if="unavailable" role="alert">Удобства не загрузились. <button @click="retry++">Повторить</button></div>
            <label v-if="codes.length && catalog.selection.length > 1" class="check">
                <input v-model="differences" type="checkbox">Только отличия в удобствах
            </label>
            <p v-if="differences && codes.length && !visibleCodes.length">Указанные удобства совпадают.</p>
            <div class="results comparison">
                <section v-for="entry in catalog.selection" :key="entry.id" class="stack">
                    <div class="cover">
                        <ListingPhoto :item="rows[entry.id]?.item || entry" />
                        <ChoiceButton :item="entry" compact />
                    </div>
                    <h2>{{ rows[entry.id]?.item?.address || entry.address }}</h2>
                    <p v-if="!rows[entry.id]" role="status">Проверяем условия…</p>
                    <template v-else-if="rows[entry.id].error">
                        <p role="alert">{{ rows[entry.id].error }}</p>
                        <button @click="retry++">Повторить</button>
                    </template>
                    <template v-else>
                        <p>{{ rows[entry.id].item.district }} · Комнат — {{ rows[entry.id].item.rooms }}</p>
                        <strong v-if="!rows[entry.id].tariff">Нет выбранного тарифа</strong>
                        <template v-else>
                            <span>{{ rows[entry.id].tariff }} за {{ trip.rental_type === 'daily' ? 'ночь' : 'месяц' }}</span>
                            <strong v-if="trip.start_date">{{ rows[entry.id].total ? 'Итого ' + money(rows[entry.id].total) : 'Даты недоступны' }}</strong>
                        </template>
                        <div v-for="amenity in visibleCodes" :key="amenity.id" class="row feature">
                            {{ amenity.name }}
                            <b>{{ rows[entry.id].item.amenity_codes?.includes(amenity.code) ? 'Есть' : 'Не указано' }}</b>
                        </div>
                        <RouterLink :to="catalog.housing(entry.id, 'compare')" class="action">Осмотреть</RouterLink>
                    </template>
                </section>
            </div>
        </template>
    </section>
</template>
