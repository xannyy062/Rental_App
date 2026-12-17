<script setup>
import { computed, nextTick, ref } from 'vue'
import { X } from '@lucide/vue'
import InputText from 'primevue/inputtext'
import { defaults, earliestCheckin, filterError, nextDay, useCatalog } from './catalog'
import { getAmenities } from './api'

const catalog = useCatalog()
const emit = defineEmits(['apply'])
const modal = ref(null)
const section = ref('all')
const draft = ref(defaults())
const error = ref('')
const amenities = ref(null)
const directoryError = ref(false)
const firstDay = ref('')
const titles = { district: 'Район Омска', dates: 'Даты поездки', price: 'Цена и тариф', rooms: 'Комнаты',
    amenity: 'Удобства', all: 'Все фильтры' }
const districts = computed(() => new Set(['Кировский', 'Ленинский', 'Октябрьский',
    'Советский', 'Центральный', ...catalog.items.map(item => item.district), catalog.filters.district].filter(Boolean)))

function show(key) {
    return section.value === 'all' || section.value === key
}

async function open(key) {
    firstDay.value = earliestCheckin()
    section.value = key
    draft.value = { ...catalog.filters, amenity: [...catalog.filters.amenity] }
    error.value = ''
    await nextTick()
    modal.value.showModal()
    if (show('amenity') && !amenities.value) {
        directoryError.value = false
        try {
            amenities.value = (await getAmenities()).items
        } catch {
            directoryError.value = true
        }
    }
}

function reset() {
    const fields = { price: ['rental_type', 'min_rate', 'max_rate'], rooms: ['rooms'], amenity: ['amenity'],
        district: ['district'], dates: ['start_date', 'end_date'] }
    const empty = defaults()
    for (const key of fields[section.value] ?? Object.keys(empty)) draft.value[key] = empty[key]
    error.value = ''
}

function submit() {
    error.value = filterError(draft.value)
    if (show('dates') && draft.value.start_date && draft.value.start_date < earliestCheckin()) {
        error.value = 'Заезд в 14:00 по Омску уже прошёл. Измените даты.'
    }
    if (error.value) return
    modal.value.close()
    emit('apply', draft.value)
}

defineExpose({ open })
</script>

<template>
    <dialog ref="modal" class="filter-dialog" aria-labelledby="dialog-title">
        <form @submit.prevent="submit">
            <div class="row">
                <h2 id="dialog-title">{{ titles[section] }}</h2>
                <button type="button" class="plain" aria-label="Закрыть" @click="modal.close()"><X /></button>
            </div>
            <template v-if="show('district')">
                <label>Район
                    <select v-model="draft.district">
                        <option value="">Все районы</option>
                        <option v-for="name in districts" :key="name">{{ name }}</option>
                    </select>
                </label>
            </template>
            <template v-if="show('dates')">
                <div class="pair">
                    <label>Заезд<input v-model="draft.start_date" type="date" :min="firstDay"></label>
                    <label>Выезд<input v-model="draft.end_date" type="date" :min="nextDay(draft.start_date || firstDay)"></label>
                </div>
            </template>
            <label v-if="show('price')">Тариф
                <select v-model="draft.rental_type" @change="draft.min_rate = draft.max_rate = ''">
                    <option value="daily">Посуточно</option>
                    <option value="monthly">За месяц</option>
                </select>
            </label>
            <div v-if="show('price')" class="pair">
                <label>От, ₽ за {{ draft.rental_type === 'daily' ? 'ночь' : 'месяц' }}<InputText v-model="draft.min_rate" inputmode="numeric" pattern="[0-9]{1,12}" placeholder="От" /></label>
                <label>До, ₽ за {{ draft.rental_type === 'daily' ? 'ночь' : 'месяц' }}<InputText v-model="draft.max_rate" inputmode="numeric" pattern="[0-9]{1,12}" placeholder="До" /></label>
            </div>
            <label v-if="show('rooms')">Количество комнат
                <input v-model="draft.rooms" type="number" min="1" max="100" placeholder="Любое">
            </label>
            <fieldset v-if="show('amenity')">
                <legend>Удобства</legend>
                <p v-if="directoryError">Не удалось загрузить удобства</p>
                <p v-else-if="!amenities">Загружаем удобства…</p>
                <p v-else-if="!amenities.length">Список удобств пуст</p>
                <label v-for="entry in amenities" :key="entry.id" class="check">
                    <input v-model="draft.amenity" type="checkbox" :value="entry.code"
                        :disabled="draft.amenity.length >= 20 && !draft.amenity.includes(entry.code)">
                    {{ entry.name }}
                </label>
            </fieldset>
            <label v-if="section === 'all'">Рейтинг владельца от
                <select v-model="draft.min_rating">
                    <option value="">Любой</option>
                    <option v-for="rating in [3, 4, 4.5, 5]" :key="rating" :value="rating">{{ rating.toLocaleString('ru') }}</option>
                </select>
            </label>
            <p v-if="error" role="alert">{{ error }}</p>
            <div class="row filter-actions">
                <button type="button" @click="reset">Сбросить</button>
                <button class="primary">Найти жильё</button>
            </div>
        </form>
    </dialog>
</template>
