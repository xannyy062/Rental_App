<script setup>
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getAmenities, post, request } from './api'
import { useCatalog } from './catalog'
import { labels, time, usePage, useTask } from './shared'
import ProtectedImage from './ProtectedImage.vue'

const id = useRoute().params.id
const router = useRouter()
const catalog = useCatalog()
const path = 'listings/' + id + '/versions'
const history = id ? usePage('accounts/me/listings/' + id + '/versions') : null
const { busy, error, run } = useTask()
const ready = ref(false)
const preview = ref(null)
const previewing = ref(false)
const version = ref('')
const address = reactive({ city: 'Омск', street: '', building: '', apartment: '' })
const data = reactive({ district: '', rooms: 1, description: '', rules: '', latitude: null, longitude: null,
    availability: [{ start: '', end: '' }], amenity_ids: [], photo_ids: [] })
const rates = reactive({ daily: '', monthly: '' })
const directory = ref([])
const previews = new Map()
const query = ref('')
const matches = ref(null)

onMounted(() => run(async () => {
    directory.value = (await getAmenities()).items
    if (id) {
        const latest = await request('accounts/me/listings/' + id + '/versions?limit=1')
        version.value = path + '/' + latest.items[0].id
        const { fields } = await request(version.value + '?include_fields=true')
        const { tariffs, ...rest } = fields
        Object.assign(data, rest)
        for (const tariff of tariffs) rates[tariff.type] = tariff.rate
    }
    ready.value = true
}))
onUnmounted(() => previews.forEach(url => URL.revokeObjectURL(url)))

function upload(event) {
    const files = Array.from(event.target.files)
    event.target.value = ''
    run(async () => {
        if (data.photo_ids.length + files.length > 10) throw new Error('Можно добавить до 10 фото')
        for (const file of files) {
            const photo = await post('uploads', file)
            previews.set(photo.id, URL.createObjectURL(file))
            data.photo_ids.push(photo.id)
        }
    })
}
function findAddress() {
    run(async () => {
        matches.value = (await request('geocoding-results?query=' + encodeURIComponent(query.value))).items
    })
}
function submit() {
    run(async () => {
        const tariffs = Object.entries(rates).filter(([, rate]) => rate !== '').map(([type, value]) => {
            const [rubles, coins = ''] = value.split(/[.,]/)
            return { type, rate: rubles + '.' + coins.padEnd(2, '0') }
        })
        if (!tariffs.length) throw new Error('Укажите хотя бы один тариф')
        if (!data.photo_ids.length) throw new Error('Добавьте хотя бы одно фото')
        const payload = { ...data, tariffs, latitude: data.latitude === '' ? null : data.latitude,
            longitude: data.longitude === '' ? null : data.longitude }
        if (!id) payload.address = address
        await post(id ? path : 'listings', payload)
        catalog.items = []
        await router.push('/owner')
    })
}
</script>
<template>
    <section class="workspace stack">
        <RouterLink to="/owner">Моё жильё</RouterLink>
        <h1>{{ id ? 'Новая версия объявления' : 'Новое объявление' }}</h1>
        <details v-if="id" open>
            <summary>История версий</summary>
            <p v-for="row in history.rows.value" :key="row.id">
                № {{ row.version_number }} · {{ labels[row.moderation_status] }} · {{ time(row.created_at) }}
                {{ row.decision?.reason }}
            </p>
            <TaskState :error="history.error.value" :busy="history.busy.value" />
            <button v-if="history.cursor.value" @click="history.load(true)">Ещё версии</button>
        </details>
        <form v-if="ready" @submit.prevent="submit">
            <fieldset v-if="!id" class="panel">
                <legend>Адрес в Омске</legend>
                <label>Улица<input v-model.trim="address.street" required maxlength="120"></label>
                <div class="pair">
                    <label>Дом<input v-model.trim="address.building" required maxlength="30"></label>
                    <label>Квартира<input v-model.trim="address.apartment" required maxlength="20"></label>
                </div>
                <small>Номер квартиры не публикуется.</small>
            </fieldset>
            <div class="pair">
                <label>Район<input v-model.trim="data.district" list="districts" required maxlength="100"></label>
                <datalist id="districts">
                    <option v-for="name in ['Центральный','Кировский','Ленинский','Советский','Октябрьский']" :key="name">{{ name }}</option>
                </datalist>
                <label>Комнат<input v-model="data.rooms" type="number" min="1" max="30" required></label>
            </div>
            <details>
                <summary>Место на карте</summary>
                <div class="stack">
                    <label>Поиск по опубликованным адресам<input v-model.trim="query" maxlength="120"></label>
                    <button type="button" :disabled="busy || query.length < 3" @click="findAddress">Найти координаты</button>
                    <p v-if="matches && !matches.length">Нет совпадений. Можно указать координаты вручную.</p>
                    <button v-for="point in matches" :key="point.address" type="button"
                        @click="data.latitude = point.latitude; data.longitude = point.longitude">{{ point.address }}</button>
                    <div class="pair">
                        <label>Широта<input v-model="data.latitude" type="number" step="0.000001" min="-90" max="90"></label>
                        <label>Долгота<input v-model="data.longitude" type="number" step="0.000001" min="-180" max="180"></label>
                    </div>
                </div>
            </details>
            <label>Описание<textarea v-model.trim="data.description" required maxlength="5000"></textarea></label>
            <label>Правила проживания<textarea v-model.trim="data.rules" maxlength="5000"></textarea></label>
            <fieldset>
                <legend>Удобства</legend>
                <label v-for="entry in directory" :key="entry.id" class="check">
                    <input v-model="data.amenity_ids" type="checkbox" :value="entry.id">{{ entry.name }}
                </label>
            </fieldset>
            <div class="pair">
                <label v-for="kind in ['daily', 'monthly']" :key="kind">{{ kind === 'daily' ? 'За ночь, ₽' : 'За месяц, ₽' }}
                    <input v-model.trim="rates[kind]" inputmode="decimal" pattern="[0-9]{1,12}([.,][0-9]{1,2})?">
                </label>
            </div>
            <h2>Свободные даты</h2>
            <div v-for="(range,n) in data.availability" :key="n" class="stack">
                <div class="pair">
                    <label>С<input v-model="range.start" type="date" required></label>
                    <label>До (дата выезда)<input v-model="range.end" type="date" required></label>
                </div>
                <button v-if="data.availability.length > 1" type="button" @click="data.availability.splice(n, 1)">Убрать период</button>
            </div>
            <button v-if="data.availability.length < 100" type="button"
                @click="data.availability.push({ start: '', end: '' })">Добавить период</button>
            <label>Фото · до 10 файлов по 5 МБ
                <input type="file" multiple accept="image/jpeg,image/png,image/webp" :disabled="busy" @change="upload">
            </label>
            <div class="actions">
                <div v-for="(photo,n) in data.photo_ids" :key="photo" class="stack">
                    <img v-if="previews.has(photo)" :src="previews.get(photo)" alt="Новое фото" width="144">
                    <ProtectedImage v-else :path="version + '/photos/' + photo" />
                    <button v-if="n" type="button" @click="data.photo_ids.unshift(...data.photo_ids.splice(n, 1))">На обложку</button>
                    <button type="button" @click="data.photo_ids.splice(n, 1)">Убрать фото</button>
                </div>
            </div>
            <button type="button" @click="previewing = true; preview.showModal()">Предпросмотр объявления</button>
            <dialog ref="preview" @close="previewing = false" aria-label="Предпросмотр объявления">
                <div class="stack">
                    <div class="row"><h2>Предпросмотр</h2><button type="button" @click="preview.close()">Закрыть</button></div>
                    <template v-if="previewing && data.photo_ids.length">
                        <img v-if="previews.has(data.photo_ids[0])" class="preview-photo" :src="previews.get(data.photo_ids[0])" alt="Обложка">
                        <ProtectedImage v-else :key="data.photo_ids[0]" :path="version + '/photos/' + data.photo_ids[0]" />
                    </template>
                    <p v-else>Добавьте фотографию</p>
                    <strong v-if="!id">{{ address.city }}, {{ address.street }} {{ address.building }}</strong>
                    <p>{{ data.district }} · Комнат — {{ data.rooms }}</p>
                    <p v-if="rates.daily">{{ rates.daily }} ₽ за ночь</p>
                    <p v-if="rates.monthly">{{ rates.monthly }} ₽ за месяц</p>
                    <p>{{ data.description }}</p><p>{{ data.rules }}</p>
                    <small>Черновик. Объявление станет доступно после одобрения.</small>
                </div>
            </dialog>
            <small v-if="id">До решения модератора объявление исчезнет из поиска.</small>
            <button class="primary" :disabled="busy">Отправить на проверку</button>
        </form>
        <TaskState :busy="busy" :error="error" />
    </section>
</template>
