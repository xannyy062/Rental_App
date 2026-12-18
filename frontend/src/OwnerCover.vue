<script setup>
import { ImageOff } from '@lucide/vue'
import ProtectedImage from './ProtectedImage.vue'
defineProps({ row: { type: Object, required: true } })
</script>
<template>
    <div class="photo">
        <ProtectedImage v-if="row.cover_id" :key="row.version_id"
            :path="'listings/' + row.id + '/versions/' + row.version_id + '/photos/' + row.cover_id" />
        <template v-else><ImageOff />Нет фото</template>
    </div>
</template>
