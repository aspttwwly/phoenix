<template>
  <dialog ref="dialog" class="workspace-dialog" :aria-labelledby="labelledby" @cancel.prevent="emit('close')" @click.self="emit('close')"><slot /></dialog>
</template>
<script setup>
import { ref, onMounted, onBeforeUnmount } from 'vue'
defineProps({ labelledby: { type: String, required: true } })
const emit = defineEmits(['close'])
const dialog = ref(null)
onMounted(() => dialog.value?.showModal())
onBeforeUnmount(() => { if (dialog.value?.open) dialog.value.close() })
</script>
<style>
.workspace-dialog{position:fixed;inset:0;width:100%;height:100%;max-width:none;max-height:none;margin:0;border:0;color:var(--ink)}
.workspace-dialog:not([open]){display:none!important}.workspace-dialog::backdrop{background:transparent}
</style>
