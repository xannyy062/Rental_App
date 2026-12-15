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

export function filterError({ start_date: start, end_date: end, min_rate: min = '', max_rate: max = '' }) {
    if (start || end) {
        if (!start || !end) return 'Укажите обе даты'
        if (start >= end) return 'Выезд должен быть позже заезда'
        if (Date.parse(end) - Date.parse(start) > 366 * 86400000) return 'Выберите период до 366 ночей'
    }
    if (min !== '' && max !== '' && BigInt(min) > BigInt(max)) return 'Проверьте диапазон цен'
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

    return { filters, items, points, cursor, loading, error, load }
})
