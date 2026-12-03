<template>
  <div class="workspace-page settings-page">
    <header class="page-heading"><div><p class="page-kicker">/ configuration</p><h1 class="page-title">{{ $t('设置') }}</h1><p class="page-description">{{ $t('查看服务商、精确模型与角色配置，保持协作环境清晰。') }}</p></div><span class="mono-label">WORKSPACE CONFIGURATION</span></header>
    <nav class="settings-tabs" :aria-label="$t('配置分类')"><button v-for="tab in tabs" :key="tab.key" type="button" @click="activeTab = tab.key" :class="{ active: activeTab === tab.key }" :aria-current="activeTab === tab.key ? 'page' : undefined"><span>{{ { providers: $t('服务商'), models: $t('模型'), roles: $t('角色') }[tab.key] }}</span><small>{{ String(Object.keys(tab.data).length).padStart(2, '0') }}</small></button></nav>
    <section v-if="activeTab === 'providers'" class="settings-list"><article v-for="([name, p], index) in Object.entries(config.providers)" :key="name" class="panel config-card"><header><div class="config-title"><span class="mono-label">PROVIDER / {{ String(index + 1).padStart(2, '0') }}</span><h2>{{ name }}</h2></div><button type="button" @click="deleteItem('providers', name)" class="delete-button">{{ $t('删除') }} <span aria-hidden="true">×</span></button></header><dl class="provider-fields"><div><dt>{{ $t('类型') }}</dt><dd>{{ p.type }}</dd></div><div class="endpoint-field"><dt>{{ $t('服务地址') }}</dt><dd>{{ p.base_url || '—' }}</dd></div><div><dt>{{ $t('本地服务') }}</dt><dd>{{ p.local ? $t('是') : $t('否') }}</dd></div><div><dt>{{ $t('超时时间') }}</dt><dd>{{ p.timeout_seconds }}s</dd></div></dl></article></section>
    <section v-if="activeTab === 'models'" class="settings-list"><article v-for="([name, m], index) in Object.entries(config.models)" :key="name" class="panel config-card"><header><div class="config-title"><span class="mono-label">MODEL / {{ String(index + 1).padStart(2, '0') }}</span><h2>{{ name }}</h2></div><button type="button" @click="deleteItem('models', name)" class="delete-button">{{ $t('删除') }} <span aria-hidden="true">×</span></button></header><dl class="model-fields"><div><dt>{{ $t('服务商') }}</dt><dd>{{ m.provider }}</dd></div><div><dt>{{ $t('精确模型 ID') }}</dt><dd>{{ m.model }}</dd></div><div><dt>{{ $t('角色') }}</dt><dd>{{ (m.roles||[]).join(', ') || '—' }}</dd></div><div><dt>{{ $t('温度参数') }}</dt><dd>{{ m.temperature }}</dd></div></dl></article></section>
    <section v-if="activeTab === 'roles'" class="settings-list"><article v-for="([id, r], index) in Object.entries(config.roles)" :key="id" class="panel config-card role-card"><header><div class="config-title"><span class="mono-label">ROLE / {{ String(index + 1).padStart(2, '0') }}</span><h2>{{ id }}</h2></div><button type="button" @click="deleteItem('roles', id)" class="delete-button" disabled :title="$t('角色删除暂不可用')">{{ $t('删除') }} <span aria-hidden="true">×</span></button></header><div class="role-prompt"><span class="mono-label">ROLE INSTRUCTIONS</span><p>{{ r.prompt || r.name || $t('暂无角色说明') }}</p></div></article></section>
    <section v-if="!Object.keys(activeData).length" class="panel settings-empty"><span class="mono-label">NOT CONFIGURED</span><h2>{{ $t('暂未配置') }}{{ { providers: $t('服务商'), models: $t('模型'), roles: $t('角色') }[activeTab] }}</h2><p>{{ $t('现有配置载入后，会在这里集中展示。') }}</p></section>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { t } from '../i18n.js'
import { useConfigStore } from '../stores/config.js'

const config = useConfigStore()
const activeTab = ref('providers')
const tabs = computed(() => [
  { key: 'providers', label: 'Providers', data: config.providers },
  { key: 'models', label: 'Models', data: config.models },
  { key: 'roles', label: 'Roles', data: config.roles },
])
const activeData = computed(() => activeTab.value === 'providers' ? config.providers : activeTab.value === 'models' ? config.models : config.roles)
const deleteItem = async (type, name) => {
  if (!confirm(t('删除 {type}/{name}？', { type: t({ providers: '服务商', models: '模型', roles: '角色' }[type] || type), name }))) return
  if (type === 'providers') await config.removeProvider(name)
  else if (type === 'models') await config.removeModel(name)
}
onMounted(() => config.fetch())
</script>

<style scoped>
.settings-tabs{display:flex;border-bottom:1px solid #a8aba0;margin-bottom:28px;gap:4px}.settings-tabs button{display:flex;align-items:center;gap:24px;padding:16px 24px;border:1px solid transparent;border-bottom:0;font-size:16px;transition:background .16s;position:relative;top:1px}.settings-tabs button small{font:13px Consolas,monospace;color:#7c8171}.settings-tabs button:hover{background:#e0e3d7}.settings-tabs button.active{background:#f8f8f4;border-color:#a8aba0;border-top:3px solid #c4e817;padding-top:14px}.settings-list{display:grid;gap:18px}.config-card{padding:24px 28px;transition:border-color .16s}.config-card:hover{border-color:#969b8e}.config-card>header{display:flex;justify-content:space-between;align-items:flex-start;gap:20px}.config-title{min-width:0}.config-title h2{font-size:18px;font-weight:500;letter-spacing:-.4px;margin-top:10px;overflow-wrap:anywhere}.delete-button{font-size:14px;display:flex;align-items:center;gap:12px;padding:6px 0 6px 12px;color:#8b4538;white-space:nowrap}.delete-button:hover{color:#b43c26;text-decoration:underline}.delete-button>span{font-size:17px;line-height:1}.config-card dl{display:grid;gap:20px;margin-top:26px;padding-top:22px;border-top:1px solid #d5d7d0}.provider-fields{grid-template-columns:1fr 2fr .7fr .8fr}.model-fields{grid-template-columns:1fr 1.2fr 1.6fr .6fr}.config-card dt{font-size:13px;color:#62645e;margin-bottom:10px}.config-card dd{font:14px/1.8 Consolas,monospace;overflow-wrap:anywhere;color:#1e1e1e}.role-prompt{margin-top:24px;padding-top:20px;border-top:1px solid #d5d7d0}.role-prompt p{font-size:15px;line-height:1.9;color:#595b56;white-space:pre-wrap;overflow-wrap:anywhere;max-height:230px;overflow:auto;margin-top:12px}.settings-empty{padding:66px 24px;text-align:center}.settings-empty h2{font-size:22px;font-weight:500;letter-spacing:-.4px;margin:18px 0 12px}.settings-empty p{font-size:15px;color:#62645e;line-height:1.9}@media(max-width:800px){.provider-fields,.model-fields{grid-template-columns:repeat(2,minmax(0,1fr))}.config-card{padding:22px}}@media(max-width:500px){.settings-tabs button{flex:1;justify-content:space-between;padding:14px;gap:12px}.settings-tabs button.active{padding-top:12px}.config-title h2{font-size:15px}.config-card dl{gap:22px 16px}.config-card>header{gap:12px}}@media(prefers-reduced-motion:reduce){*{transition:none!important}}
.config-card,.config-card dl>*,.settings-list{min-width:0}
.settings-tabs button{min-width:0;flex-wrap:wrap;line-height:1.6}.config-card dt{line-height:1.6;overflow-wrap:anywhere}
</style>
