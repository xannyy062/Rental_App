<script setup>
import { computed, defineAsyncComponent, nextTick, ref } from 'vue'
import { CalendarDays, ChevronDown, LayoutGrid, MapPin, Map, SlidersHorizontal } from '@lucide/vue'
import { defaults, useCatalog } from './catalog'
import FilterDialog from './FilterDialog.vue'
import ListingTile from './ListingTile.vue'

const CatalogMap = defineAsyncComponent(() => import('./CatalogMap.vue'))
const catalog = useCatalog()
const dialog = ref(null)
const onMap = ref(false)
const filters = computed(() => catalog.filters)
const selected = computed(() => filters.value.rental_type === 'monthly' || searchSummary.value || hasPrice.value || filters.value.rooms
    || filters.value.amenity.length || filters.value.min_rating)
const hasPrice = computed(() => filters.value.min_rate !== '' || filters.value.max_rate !== '')
const date = new Intl.DateTimeFormat('ru', { day: 'numeric', month: 'short', timeZone: 'UTC' })
const dates = computed(() => filters.value.start_date
    ? date.formatRange(new Date(filters.value.start_date), new Date(filters.value.end_date)) : '')
const searchSummary = computed(() => [filters.value.district, dates.value].filter(Boolean).join(', '))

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
    <section>
        <div class="row heading">
            <h1>Жильё <em>в Омске</em></h1>
            <div v-if="catalog.points.length" class="view-mode">
                <button :aria-pressed="!onMap" @click="onMap = false"><LayoutGrid />Списком</button>
                <button :aria-pressed="onMap" @click="onMap = true"><Map />На карте</button>
            </div>
        </div>
        <div class="toolbar">
            <button class="primary" @click="dialog.open('dates')"><CalendarDays />{{ dates || 'Выбрать даты' }}</button>
            <button @click="dialog.open('district')"><MapPin />{{ filters.district || 'Все районы' }}<ChevronDown /></button>
            <button :class="{ active: hasPrice }" @click="dialog.open('price')">
                {{ filters.rental_type === 'monthly' ? 'За месяц' : 'Цена' }}<ChevronDown />
            </button>
            <button :class="{ active: selected }" @click="dialog.open('all')"><SlidersHorizontal />Фильтры</button>
            <button v-if="selected" class="plain" @click="apply(defaults())">Сбросить</button>
            <small v-if="catalog.items.length">Показано {{ catalog.items.length }}</small>
        </div>
        <FilterDialog ref="dialog" @apply="apply" />
        <template v-if="onMap">
            <CatalogMap :points="catalog.points" :kind="filters.rental_type" @select="select" />
            <p v-if="catalog.points.length < catalog.items.length">Часть объявлений без координат видна только в списке.</p>
        </template>
        <section v-else-if="catalog.items.length" class="results" aria-label="Результаты поиска">
            <ListingTile v-for="item in catalog.items" :key="item.id" :item="item" :kind="filters.rental_type" />
        </section>
        <div v-if="catalog.loading" class="status" role="status">Загружаем объявления…</div>
        <div v-else-if="catalog.error" class="status" role="alert">
            <h2>{{ catalog.error }}</h2>
            <button @click="catalog.load(!!catalog.cursor)">Повторить</button>
        </div>
        <div v-else-if="!catalog.items.length" class="status" role="status">
            <h2>Ничего не найдено</h2>
            <button @click="dialog.open('all')">Изменить фильтры</button>
        </div>
        <button v-else-if="catalog.cursor && !onMap" class="more" @click="catalog.load(true)">Показать ещё</button>
    </section>
</template>
