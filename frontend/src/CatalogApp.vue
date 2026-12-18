<script setup>
import { computed, defineAsyncComponent, nextTick, ref } from 'vue'
import { CalendarDays, ChevronDown, LayoutGrid, MapPin, Map, SlidersHorizontal, X } from '@lucide/vue'
import { defaults, useCatalog } from './catalog'
import FilterDialog from './FilterDialog.vue'
import ListingTile from './ListingTile.vue'

const CatalogMap = defineAsyncComponent(() => import('./CatalogMap.vue'))
const catalog = useCatalog()
const dialog = ref(null)
const onMap = ref(false)
const filters = computed(() => catalog.filters)
const selected = computed(() => filters.value.rental_type === 'monthly' || dates.value || filters.value.district || hasPrice.value || extras.value.length)
const hasPrice = computed(() => filters.value.min_rate !== '' || filters.value.max_rate !== '')
const date = new Intl.DateTimeFormat('ru', { day: 'numeric', month: 'short', timeZone: 'UTC' })
const dates = computed(() => filters.value.start_date
    ? date.formatRange(new Date(filters.value.start_date), new Date(filters.value.end_date)) : '')
const extras = computed(() => {
    const { rooms, min_rating, amenity } = filters.value
    return [
        rooms && ['rooms', 'Комнат — ' + rooms],
        min_rating && ['min_rating', 'Рейтинг от ' + min_rating.toLocaleString('ru')],
        amenity.length && ['amenity', 'Удобств — ' + amenity.length],
    ].filter(Boolean)
})
const priceText = computed(() => {
    const { min_rate, max_rate } = filters.value
    const rub = amount => Number(amount).toLocaleString('ru', { useGrouping: 'always' })
    if (min_rate && max_rate) return rub(min_rate) + '–' + rub(max_rate) + ' ₽'
    if (min_rate || max_rate) return (min_rate ? 'От ' : 'До ') + rub(min_rate || max_rate) + ' ₽'
    return 'Цена'
})

function switchTariff(rental_type) {
    if (filters.value.rental_type !== rental_type) {
        apply({ ...filters.value, rental_type, min_rate: '', max_rate: '' })
    }
}

function apply(values) {
    onMap.value = false
    catalog.trip = null
    catalog.filters = values
    catalog.load()
}

async function select(id) {
    onMap.value = false
    await nextTick()
    const tile = document.getElementById('listing-' + id)
    tile?.focus()
    tile?.scrollIntoView({ block: 'center' })
}

if (!catalog.items.length) catalog.load()
</script>

<template>
    <section class="catalog">
        <div class="row heading">
            <h1>Жильё <em>в Омске</em></h1>
            <div v-if="catalog.points.length" class="view-mode" role="group" aria-label="Вид каталога">
                <button :aria-pressed="!onMap" @click="onMap = false"><LayoutGrid />Списком</button>
                <button :aria-pressed="onMap" @click="onMap = true"><Map />На карте</button>
            </div>
        </div>
        <div class="toolbar">
            <div class="view-mode duration" role="group" aria-label="Срок аренды">
                <button :aria-pressed="filters.rental_type === 'daily'" @click="switchTariff('daily')">Посуточно</button>
                <button :aria-pressed="filters.rental_type === 'monthly'" @click="switchTariff('monthly')">Надолго</button>
            </div>
            <button class="primary" @click="dialog.open('dates')"><CalendarDays />{{ dates || 'Выбрать даты' }}</button>
            <button :class="{ active: filters.district }" @click="dialog.open('district')"><MapPin />{{ filters.district || 'Все районы' }}<ChevronDown /></button>
            <button :class="{ active: hasPrice }" @click="dialog.open('price')">
                {{ priceText }}<ChevronDown />
            </button>
            <button :class="{ active: extras.length }" @click="dialog.open('all')"><SlidersHorizontal />Фильтры</button>
            <button v-if="selected" class="plain" @click="apply(defaults())">Сбросить</button>
            <small v-if="catalog.items.length" role="status">Показано {{ catalog.items.length }}</small>
        </div>
        <div v-if="extras.length" class="actions extras">
            <button v-for="[key, label] in extras" :key="key" :aria-label="'Убрать фильтр · ' + label"
                @click="apply({ ...filters, [key]: defaults()[key] })">{{ label }} <X /></button>
        </div>
        <FilterDialog ref="dialog" @apply="apply" />
        <template v-if="onMap">
            <CatalogMap :points="catalog.points" :kind="filters.rental_type" @select="select" />
            <p v-if="catalog.points.length < catalog.items.length">Часть объявлений без координат видна только в списке.</p>
        </template>
        <section v-else-if="catalog.items.length" class="results" aria-label="Результаты поиска">
            <ListingTile v-for="item in catalog.items" :key="item.id" :item="item" :kind="filters.rental_type" />
        </section>
        <div v-if="catalog.loading && !catalog.items.length" class="results" role="status" aria-label="Загружаем объявления">
            <div v-for="i in 6" :key="i" class="skeleton" aria-hidden="true"><div class="photo"></div></div>
        </div>
        <div v-else-if="catalog.loading" class="status" role="status">Загружаем объявления…</div>
        <div v-else-if="catalog.error" class="status" role="alert">
            <h2>{{ catalog.error }}</h2>
            <button @click="catalog.load(!!catalog.cursor)">Повторить</button>
        </div>
        <div v-else-if="!catalog.items.length" class="status" role="status">
            <h2>Ничего не найдено</h2>
            <p>Попробуйте соседний район, другие даты или более широкий диапазон цен.</p>
            <button @click="dialog.open('all')">Изменить фильтры</button>
        </div>
        <button v-else-if="catalog.cursor && !onMap" class="more" @click="catalog.load(true)">Показать ещё</button>
    </section>
</template>
