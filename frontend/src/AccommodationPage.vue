<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { MapPin } from '@lucide/vue'
import { account, getAmenities, getDetails, post, request } from './api'
import { filterError, located, price, useCatalog } from './catalog'
import { day, money, useTask } from './shared'
import CatalogMap from './CatalogMap.vue'
import ReviewsList from './ReviewsList.vue'

const route = useRoute()
const router = useRouter()
const catalog = useCatalog()
const id = route.params.id
const path = 'listings/' + id
const item = ref(null)
const photos = ref([])
const index = ref(0)
const amenities = ref([])
const own = ref(false)
const onMap = ref(false)
const kind = ref(route.query.tariff === 'monthly' ? 'monthly' : 'daily')
const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Omsk' }).format(new Date())
const after = n => new Date(Date.parse(today) + n * 86400000).toISOString().slice(0, 10)
const start = ref(route.query.start || catalog.filters.start_date || after(1))
const end = ref(route.query.end || catalog.filters.end_date || after(3))
const { error, busy, run } = useTask()
const periods = ref([])
const total = ref('')
const warning = ref('')
const checking = ref(false)
const nights = computed(() => (Date.parse(end.value) - Date.parse(start.value)) / 86400000)
const plural = new Intl.PluralRules('ru')
const nightsText = computed(() => nights.value + ' ' + ({ one: 'ночь', few: 'ночи', many: 'ночей' })[plural.select(nights.value)])
const active = computed(() => !account.value || account.value.status === 'ACTIVE')
const picture = photo => '/v1/' + path + '/photos/' + photo

async function ownsListing() {
    if (!account.value || !active.value) return false
    let cursor = ''
    do {
        const page = await request('accounts/me/listings?limit=100' + cursor)
        if (page.items.some(entry => entry.id === id)) return true
        cursor = page.next_cursor && '&cursor=' + encodeURIComponent(page.next_cursor)
    } while (cursor)
    return false
}

async function load() {
    item.value = await getDetails(id)
    photos.value = item.value.photo_ids || []
    if (!item.value.tariffs.some(t => t.type === kind.value)) kind.value = item.value.tariffs[0]?.type
    const [available, directory, isOwner] = await Promise.all([
        request(path + '/availability?start_date=' + today + '&end_date=' + after(366)), getAmenities(), ownsListing(),
    ])
    own.value = isOwner
    periods.value = available.periods
    amenities.value = directory.items.filter(entry => item.value.amenity_codes?.includes(entry.code))
}
onMounted(() => run(load))
watch([item, start, end, kind], async (_, previous, cleanup) => {
    total.value = ''
    checking.value = false
    warning.value = filterError({ start_date: start.value, end_date: end.value })
    if (!item.value || warning.value || !start.value || !end.value) return
    if (start.value < today) { warning.value = 'Выберите будущие даты'; return }
    let current = true
    cleanup(() => { current = false })
    checking.value = true
    try {
        const query = new URLSearchParams({ start_date: start.value, end_date: end.value, rental_type: kind.value })
        const result = await request(path + '/availability?' + query)
        if (!current) return
        total.value = result.total_price || ''
        if (!total.value) warning.value = 'Эти даты недоступны. Выберите другой период.'
    } catch (reason) {
        if (current) warning.value = reason.message
    } finally { if (current) checking.value = false }
}, { flush: 'sync' })

let attempt
function enter() {
    if (account.value) return true
    const next = router.resolve({ path: route.path, query: { start: start.value, end: end.value, tariff: kind.value } })
    router.push({ path: '/login', query: { next: next.fullPath } })
    return false
}
function reserve() {
    if (!total.value || own.value || !enter()) return
    run(async () => {
        const body = { listing_id: id, start_date: start.value, end_date: end.value, rental_type: kind.value }
        const payload = JSON.stringify(body)
        if (attempt?.payload !== payload) attempt = { payload, key: crypto.randomUUID() }
        try {
            const booking = await post('bookings', body, { 'Idempotency-Key': attempt.key })
            catalog.items = []
            await router.push('/bookings/' + booking.id)
        } catch (reason) {
            if (reason.code === 'dates-unavailable') {
                total.value = ''
                await load()
            }
            throw reason
        }
    })
}
function chat() {
    if (enter()) run(async () => {
        const conversation = await post('conversations', { listing_id: id })
        await router.push('/chat/' + conversation.id)
    })
}
function removePhoto() {
    photos.value = photos.value.filter((_, n) => n !== index.value)
    index.value = 0
}
</script>
<template>
    <div v-if="!item" class="stack">
        <TaskState :busy="busy" :error="error" />
        <RouterLink to="/">Вернуться к поиску</RouterLink>
    </div>
    <section v-else class="housing">
        <div class="summary">
            <h1>{{ item.address.replace(/^Омск, /, '') }}</h1>
            <p>Омск, {{ item.district }} · Комнат — {{ item.rooms }}</p>
        </div>
        <button v-if="located(item)" class="map-button place" @click="onMap = !onMap">
            <MapPin />{{ onMap ? 'К фотографиям' : 'На карте' }}
        </button>
        <div class="gallery">
            <CatalogMap v-if="onMap" :points="[item]" :kind="kind" @select="onMap = false" />
            <template v-else>
                <img v-if="photos.length" :src="picture(photos[index])" :alt="item.address" @error="removePhoto">
                <div v-else class="photo">Нет фото</div>
                <div v-if="photos.length > 1" class="thumbs">
                    <button v-for="(photo, n) in photos" :key="photo" :aria-pressed="index === n"
                        :aria-label="'Фото ' + (n + 1)" @click="index = n"><img :src="picture(photo)" alt=""></button>
                </div>
            </template>
        </div>
        <form class="panel reservation" @submit.prevent="reserve">
            <h2>{{ price(item, kind) }} / {{ kind === 'daily' ? 'ночь' : 'месяц' }}</h2>
            <select v-if="item.tariffs.length > 1" v-model="kind" aria-label="Тариф">
                <option value="daily">Посуточно</option><option value="monthly">За месяц</option>
            </select>
            <label>Заезд<input v-model="start" type="date" :min="today" required></label>
            <label>Выезд<input v-model="end" type="date" :min="start" required></label>
            <p v-if="checking" role="status">Проверяем даты…</p>
            <p v-else-if="warning" role="alert">{{ warning }}</p>
            <p v-else-if="total" class="nights">{{ nightsText }}</p>
            <TaskState :busy="busy" :error="error" />
            <div class="booking-bar">
                <div class="row"><span>Итого</span><strong aria-live="polite">{{ total ? money(total) : '—' }}</strong></div>
                <RouterLink v-if="own" class="primary" :to="'/owner/' + id">Редактировать</RouterLink>
                <button v-else class="primary" :disabled="busy || !total || !active">Забронировать</button>
            </div>
        </form>
        <div class="stack description">
            <p>{{ item.description }}</p>
            <p v-if="amenities.length">{{ amenities.map(a => a.name).join(' · ') }}</p>
            <h2>Правила проживания</h2><p>{{ item.rules || 'Не указаны' }}</p>
            <details><summary>Свободные даты на год</summary>
                <p v-for="period in periods" :key="period.start_date">{{ day(period.start_date) }} — {{ day(period.end_date) }}</p>
                <p v-if="!periods.length">Свободных дат нет</p>
            </details>
            <div v-if="!own" class="actions">
                <button v-if="active" :disabled="busy" @click="chat">Написать владельцу</button>
                <RouterLink :to="'/complaints/listing/' + id">Пожаловаться</RouterLink>
            </div>
            <ReviewsList :path="path + '/reviews'" />
        </div>
    </section>
</template>
