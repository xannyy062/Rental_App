import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { findListings } from './api'

export function defaults() {
    return { rental_type: 'daily', district: '', start_date: '', end_date: '', min_rate: '', max_rate: '',
        rooms: '', amenity: [], min_rating: '' }
}

export function searchParams(filters, cursor) {
    const query = new URLSearchParams({ rental_type: 'daily', limit: '12' })
    for (const [key, value] of Object.entries(filters)) {
        if (key === 'amenity') value.forEach(code => query.append(key, code))
        else if (value !== '') query.set(key, key.endsWith('_rate') ? value + '.00' : value)
    }
    if (cursor) query.set('cursor', cursor)
    return query
}

export function earliestCheckin(now = new Date()) {
    const hour = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Omsk', hour: '2-digit', hourCycle: 'h23' }).format(now)
    const day = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Omsk' }).format(now)
    return Number(hour) < 14 ? day : nextDay(day)
}

export function nextDay(day) {
    if (!day || !validDay(day) || day === '9999-12-31') return ''
    return new Date(Date.parse(day) + 86400000).toISOString().slice(0, 10)
}

function validDay(day) {
    return /^\d{4}-\d{2}-\d{2}$/.test(day) && Number.isFinite(Date.parse(day))
        && new Date(day).toISOString().startsWith(day)
}

export function filterError({ start_date: start, end_date: end, min_rate: min = '', max_rate: max = '' }) {
    if (start || end) {
        if (!start || !end) return 'Укажите обе даты'
        if (!validDay(start) || !validDay(end)) return 'Проверьте даты поездки'
        if (start >= end) return 'Выезд должен быть позже заезда'
        if (Date.parse(end) - Date.parse(start) > 366 * 86400000) return 'Выберите период до 366 ночей'
    }
    if ([min, max].some(value => value !== '' && !/^\d{1,12}$/.test(value))) return 'Укажите цену в целых рублях'
    if (min !== '' && max !== '' && Number(min) > Number(max)) return 'Проверьте диапазон цен'
    return ''
}

const rubles = new Intl.NumberFormat('ru-RU', { useGrouping: 'always' })
export function price(item, kind = 'daily') {
    const rate = item.tariffs.find(t => t.type === kind)?.rate
    return rate ? rubles.format(rate) + ' ₽' : ''
}

export function located(item) {
    return Number.isFinite(item.latitude) && Math.abs(item.latitude) <= 90
        && Number.isFinite(item.longitude) && Math.abs(item.longitude) <= 180
}

export const useCatalog = defineStore('catalog', () => {
    const filters = ref(defaults())
    const items = ref([])
    const origin = ref(null)
    const selection = ref([])
    const visited = ref([])
    const trip = ref(null)
    const details = ref({})

    function toggle(item) {
        const index = selection.value.findIndex(row => row.id === item.id)
        if (index >= 0) selection.value.splice(index, 1)
        else if (selection.value.length < 3) selection.value.push(item)
    }

    function housing(id, source = '') {
        const { start_date, end_date, rental_type } = (source === 'compare' || id === trip.value?.id)
            && trip.value ? trip.value : filters.value
        return { path: '/housing/' + id, query: {
            tariff: rental_type, start: start_date || undefined, end: end_date || undefined,
            from: source || undefined,
        } }
    }
    const points = computed(() => items.value.filter(located))
    const cursor = ref(null)
    const loading = ref(false)
    const error = ref('')
    let current

    async function load(next = false) {
        current?.abort()
        current = new AbortController()
        const { signal } = current
        error.value = ''
        loading.value = true
        if (!next) {
            origin.value = null
            details.value = {}
            items.value = []
            cursor.value = null
        }
        try {
            const page = await findListings(searchParams(filters.value, cursor.value), signal)
            if (signal.aborted) return
            items.value.push(...page.items)
            cursor.value = page.next_cursor
        } catch (reason) {
            if (!signal.aborted) {
                error.value = reason.status === 422 ? 'Проверьте параметры поиска'
                    : 'Не удалось загрузить объявления'
            }
        } finally {
            if (!signal.aborted) loading.value = false
        }
    }

    return { filters, items, points, cursor, loading, error, load, origin, selection, toggle,
        visited, trip, housing, details }
})
