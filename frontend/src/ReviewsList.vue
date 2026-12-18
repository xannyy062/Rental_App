<script setup>
import { onMounted, ref } from 'vue'
import { request } from './api'
import { time, useTask } from './shared'
const props = defineProps({ path: String, title: { type: String, default: 'Отзывы о владельце' } })
const reviews = ref(null)
const { busy, error, run } = useTask()
function load() {
    run(async () => {
        const cursor = reviews.value?.next_cursor
        const data = await request(props.path + (cursor ? '?cursor=' + encodeURIComponent(cursor) : ''))
        reviews.value = { ...data, items: [...(reviews.value?.items || []), ...data.items] }
    })
}
onMounted(load)
</script>
<template>
    <section class="stack">
        <h2>{{ title }}</h2>
        <TaskState :busy="busy" :error="error" />
        <button v-if="error && !reviews" @click="load">Повторить загрузку отзывов</button>
        <template v-if="reviews">
            <p v-if="reviews.review_count">Средняя оценка {{ reviews.average_rating.toLocaleString('ru') }} из 5</p>
            <p v-else>Отзывов пока нет</p>
            <div v-for="review in reviews.items" :key="review.id" class="record">
                <b>{{ review.rating }} из 5</b> · {{ time(review.created_at) }}
                <p>{{ review.body }}</p>
            </div>
            <button v-if="reviews.next_cursor" :disabled="busy" @click="load">Ещё отзывы</button>
        </template>
    </section>
</template>
