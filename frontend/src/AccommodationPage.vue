<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ChoiceButton from './ChoiceButton.vue'
import { ArrowLeft, ChevronLeft, ChevronRight, MapPin, MessageCircle, Check } from '@lucide/vue'
import { account, getAmenities, getDetails, post, request } from './api'
import { earliestCheckin, filterError, located, nextDay, price, useCatalog } from './catalog'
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
const comparing = route.query.from === 'compare'
const back = comparing ? '/compare' : '/'
const siblings = computed(() => comparing ? catalog.selection : catalog.items)
const position = computed(() => siblings.value.findIndex(row => row.id === id))
const kind = ref((route.query.tariff || catalog.filters.rental_type) === 'monthly' ? 'monthly' : 'daily')
const loaded = ref(false)
const retry = ref(0)
const saved = catalog.trip?.id === id && !comparing ? catalog.trip : null
const today = earliestCheckin()
const after = n => new Date(Date.parse(today) + n * 86400000).toISOString().slice(0, 10)
const start = ref(saved?.start_date ?? String(route.query.start || catalog.filters.start_date))
const end = ref(saved?.end_date ?? String(route.query.end || catalog.filters.end_date))
if (saved) kind.value = saved.rental_type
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
    const page = await request('accounts/me/listings?listing_id=' + id)
    return page.items.some(entry => entry.id === id)
}

async function load() {
    loaded.value = false
    item.value = await getDetails(id)
    catalog.details[id] = item.value
    if (!catalog.visited.includes(id)) catalog.visited.push(id)
    photos.value = item.value.photo_ids || []
    if (!item.value.tariffs.some(t => t.type === kind.value)) kind.value = item.value.tariffs[0]?.type
    const [available, directory, isOwner] = await Promise.all([
        request(path + '/availability?start_date=' + today + '&end_date=' + after(366)), getAmenities(), ownsListing(),
    ])
    loaded.value = true
    own.value = isOwner
    periods.value = available.periods
    amenities.value = directory.items.filter(entry => item.value.amenity_codes?.includes(entry.code))
}
onMounted(() => run(load))
watch([item, start, end, kind, retry], async (_, previous, cleanup) => {
    total.value = ''
    checking.value = false
    warning.value = filterError({ start_date: start.value, end_date: end.value })
    if (!item.value || warning.value) return
    if (!start.value && !end.value) {
        catalog.trip = { id, start_date: '', end_date: '', rental_type: kind.value }
        return
    }
    if (start.value < earliestCheckin()) { warning.value = 'Заезд в 14:00 по Омску уже прошёл. Измените даты.'; return }
    catalog.trip = { id, start_date: start.value, end_date: end.value, rental_type: kind.value }
    const controller = new AbortController()
    const { signal } = controller
    cleanup(() => controller.abort())
    checking.value = true
    try {
        const query = new URLSearchParams({ start_date: start.value, end_date: end.value, rental_type: kind.value })
        const result = await request(path + '/availability?' + query, { signal })
        if (signal.aborted) return
        total.value = result.total_price || ''
        if (!total.value) warning.value = 'Эти даты недоступны. Выберите другой период.'
    } catch (reason) {
        if (!signal.aborted) warning.value = reason.message
    } finally { if (!signal.aborted) checking.value = false }
}, { flush: 'sync' })

let attempt
function enter() {
    if (account.value) return true
    const next = router.resolve({ path: route.path, query: { ...route.query, start: start.value, end: end.value, tariff: kind.value } })
    router.push({ path: '/login', query: { next: next.fullPath } })
    return false
}
function reserve() {
    if (start.value && start.value < earliestCheckin()) { retry.value++; return }
    if (!loaded.value || !total.value || own.value || !enter()) return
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
        <button v-if="error" @click="run(load)">Повторить</button>
        <RouterLink :to="back">Вернуться к результатам</RouterLink>
    </div>
    <section v-else class="inspection stack">
        <div class="row heading">
            <div class="actions">
                <RouterLink :to="back" class="back"><ArrowLeft />{{ comparing ? 'К сравнению' : 'К поиску' }}</RouterLink>
                <template v-if="position >= 0">
                    <small>{{ position + 1 }} из {{ siblings.length }}</small>
                    <button v-for="delta in [-1, 1]" :key="delta" class="round"
                        :aria-label="delta < 0 ? 'Предыдущее жильё' : 'Следующее жильё'" :disabled="!siblings[position + delta]"
                        @click="$router.replace(catalog.housing(siblings[position + delta].id, comparing ? 'compare' : ''))">
                        <ChevronLeft v-if="delta < 0" /><ChevronRight v-else />
                    </button>
                </template>
            </div>
            <ChoiceButton :item="item" />
        </div>
        <div class="housing">
            <div class="summary">
                <h1>{{ item.address.replace(/^Омск, /, '') }}</h1>
                <p>Омск · {{ item.district }} · Комнат — {{ item.rooms }}</p>
                <button v-if="located(item)" class="map-button place" @click="onMap = !onMap">
                    <MapPin />{{ onMap ? 'К фотографиям' : 'На карте' }}
                </button>
            </div>
            <div class="gallery" @keydown.right.prevent="index = (index + 1) % (photos.length || 1)"
                @keydown.left.prevent="index = (index + photos.length - 1) % (photos.length || 1)">
                <CatalogMap v-if="onMap" :points="[item]" :kind="kind" @select="onMap = false" />
                <template v-else>
                    <div v-if="photos.length" class="large-photo">
                        <img :key="photos[index]" :src="picture(photos[index])" :alt="item.address" @error="removePhoto">
                        <template v-if="photos.length > 1">
                            <button class="round" aria-label="Предыдущее фото" @click="index = (index + photos.length - 1) % photos.length"><ChevronLeft /></button>
                            <button class="round" aria-label="Следующее фото" @click="index = (index + 1) % photos.length"><ChevronRight /></button>
                            <span class="seen">{{ index + 1 }} / {{ photos.length }}</span>
                        </template>
                    </div>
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
                <div class="pair dates">
                    <label>Заезд<input v-model="start" type="date" :min="today" required></label>
                    <label>Выезд<input v-model="end" type="date" :min="nextDay(start || today)" required></label>
                </div>
                <small v-if="!start && !end">Выберите даты для расчёта стоимости поездки.</small>
                <p v-if="checking" role="status">Проверяем даты…</p>
                <p v-else-if="warning" role="alert">{{ warning }}</p>
                <p v-else-if="total" class="nights">{{ nightsText }}</p>
                <TaskState :busy="busy" :error="error" />
                <button v-if="!loaded && error" type="button" @click="run(load)">Повторить загрузку</button>
                <button v-if="warning && !checking && start && end" type="button" @click="retry++">Проверить даты снова</button>
                <div class="booking-bar">
                    <div class="row"><span>Итого</span><strong aria-live="polite">{{ total ? money(total) : '—' }}</strong></div>
                    <RouterLink v-if="own" class="primary" :to="'/owner/' + id">Редактировать</RouterLink>
                    <button v-else class="primary" :disabled="busy || !total || !active || !loaded">Отправить заявку</button>
                    <small v-if="!active">Новые заявки недоступны для заблокированного профиля.</small>
                    <small v-else-if="!own">{{ account ? 'Сумма предварительная.' : 'Для заявки потребуется вход.' }} Бронь подтверждает владелец.</small>
                </div>
            </form>
            <div class="stack description">
                <div v-if="loaded && !own" class="actions">
                    <button v-if="active" :disabled="busy" @click="chat"><MessageCircle />Написать владельцу</button>
                    <RouterLink :to="'/complaints/listing/' + id">Пожаловаться</RouterLink>
                </div>
                <p>{{ item.description }}</p>
                <div v-if="amenities.length" class="amenities">
                    <span v-for="entry in amenities" :key="entry.id"><Check />{{ entry.name }}</span>
                </div>
                <h2>Правила проживания</h2><p>{{ item.rules || 'Не указаны' }}</p>
                <details v-if="loaded"><summary>Свободные даты на год</summary>
                    <p v-for="period in periods" :key="period.start_date">{{ day(period.start_date) }} — {{ day(period.end_date) }}</p>
                    <p v-if="!periods.length">Свободных дат нет</p>
                </details>
                <ReviewsList :path="path + '/reviews'" />
            </div>
        </div>
    </section>
</template>
