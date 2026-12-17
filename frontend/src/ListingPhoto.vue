<script setup>
import { ref, watch } from 'vue'
import { ImageOff } from '@lucide/vue'

const props = defineProps({ item: { type: Object, required: true }, mini: Boolean, index: { type: Number, default: 0 } })
const failed = ref(false)
watch(() => [props.item, props.index], () => { failed.value = false })
</script>
<template>
    <div class="photo">
        <img v-if="!failed && item.photo_ids?.[index]" :src="'/v1/listings/' + item.id + '/photos/' + item.photo_ids[index]"
            loading="lazy" decoding="async" :alt="mini ? '' : item.address" @error="failed = true">
        <template v-else>
            <ImageOff />
            <template v-if="!mini">Нет фото</template>
            <button v-if="failed && !mini" type="button" class="plain" @click="failed = false">Повторить загрузку фото</button>
        </template>
    </div>
</template>
