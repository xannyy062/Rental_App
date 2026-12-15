<script setup>
defineProps({ busy: Boolean, error: String, notice: String, empty: Boolean })
</script>
<template>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="busy" role="status">Загрузка…</p>
    <p v-else-if="notice" role="status">{{ notice }}</p>
    <p v-else-if="empty">Здесь пока ничего нет</p>
</template>
