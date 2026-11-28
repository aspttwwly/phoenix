<template>
  <section class="panel gov-panel" aria-label="模型生命周期与时点能力治理">
    <div class="gov-head">
      <div class="gov-title-wrap">
        <span class="gov-tag">MODEL GOVERNANCE // 去单模型依赖</span>
        <strong class="gov-title">岗位槽位 × 模型生命周期 × 时点能力记分卡</strong>
        <span v-if="governance?.counts" class="gov-summary">
          在役 {{ governance.counts.active }} · 观察 {{ governance.counts.probation }} · 已退役 {{ governance.counts.retired }}
          <template v-if="governance.counts.alerts > 0"> · ⚠ {{ governance.counts.alerts }} 项漂移提醒</template>
        </span>
      </div>
      <div class="gov-actions">
        <button
          v-if="quest"
          type="button"
          class="btn-ignition gov-btn"
          :disabled="!!busy"
          title="用 4 条固定对照样本在线检测 JEV v2 哨兵是否存在静默漂移"
          @click="runJevCanary"
        >
          {{ busy === 'canary' ? '金丝雀体检中…' : '🧪 一键金丝雀体检 (JEV v2)' }}
        </button>
        <button type="button" class="gov-close" @click="emit('close')">关闭 ×</button>
      </div>
    </div>

    <p v-if="errorMsg" class="gov-alert gov-alert--err" role="alert">{{ errorMsg }}</p>
    <p v-if="okMsg" class="gov-alert gov-alert--ok" role="status">{{ okMsg }}</p>

    <!-- Layer 1: Stable Research Role Slots (Decoupled from Vendors) -->
    <div class="gov-slots" v-if="governance?.role_slots?.length">
      <div v-for="slot in governance.role_slots" :key="slot.slot" class="gov-slot-card">
        <div class="gov-slot-top">
          <strong>{{ slot.label }}</strong>
          <span class="gov-mono">{{ slot.slot }}</span>
        </div>
        <p class="gov-slot-desc">{{ slot.desc }}</p>
        <div class="gov-slot-holders">
          <span
            v-for="h in slot.holders"
            :key="`${slot.slot}-${h.model_key}`"
            class="gov-holder-pill"
            :class="{ 'is-probation': h.status === 'probation' }"
          >
            <i :style="{ background: h.color }"></i>{{ h.display_name }}
          </span>
          <span v-if="!slot.holders.length" class="gov-muted">暂无在役指派</span>
        </div>
      </div>
    </div>

    <!-- Layer 2: Point-in-Time Model Scorecard & Lifecycle Controls -->
    <div class="overflow-x-auto" v-if="governance?.models?.length">
      <table class="gov-table">
        <thead>
          <tr>
            <th>模型（动态注册）</th>
            <th>生命周期状态</th>
            <th>承担岗位</th>
            <th>时点版本快照</th>
            <th>产出 / GO / 窗外通过</th>
            <th>ROBUST / JEV 通过</th>
            <th>健康 / 降智预警</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="m in governance.models"
            :key="m.model_key"
            :class="{ 'is-retired': m.status === 'retired' }"
          >
            <td>
              <div class="gov-model-cell">
                <i class="gov-dot" :style="{ background: m.color }"></i>
                <div>
                  <strong>{{ m.display_name }}</strong>
                  <div class="gov-mono gov-muted">{{ m.model_key }}</div>
                </div>
              </div>
            </td>
            <td>
              <select
                class="gov-select"
                :value="m.status"
                :disabled="busy === m.model_key"
                :aria-label="`${m.display_name} 生命周期状态`"
                @change="changeStatus(m, $event.target.value)"
              >
                <option value="active">在役 (active)</option>
                <option value="probation">观察中 (probation)</option>
                <option value="retired">已退役 (retired)</option>
              </select>
            </td>
            <td>
              <div class="gov-role-tags">
                <span
                  v-for="r in (m.observed_roles?.length ? m.observed_roles : m.assigned_roles)"
                  :key="`${m.model_key}-${r}`"
                  class="gov-role-tag"
                >
                  {{ roleLabelZh(r) }}
                </span>
              </div>
            </td>
            <td class="gov-mono">
              <div v-if="m.snapshots?.length">{{ m.snapshots.slice(0, 2).join(' · ') }}</div>
              <div v-else class="gov-muted">—</div>
            </td>
            <td class="gov-mono">
              <template v-if="m.metrics.candidates_total > 0">
                {{ m.metrics.candidates_total }} 笔 / {{ m.metrics.go_count }} GO
                <span v-if="m.metrics.oos_checked > 0">
                  · 窗外 {{ m.metrics.oos_passed }}/{{ m.metrics.oos_checked }}
                </span>
              </template>
              <template v-else-if="m.metrics.audit_actions > 0">
                审计/预检 {{ m.metrics.audit_actions }} 次
              </template>
              <template v-else>待命</template>
            </td>
            <td class="gov-mono">
              <template v-if="m.metrics.candidates_total > 0">
                ROBUST {{ m.metrics.robust_count }}
                <span v-if="m.metrics.jev_checked > 0">
                  · JEV {{ m.metrics.jev_passed }}/{{ m.metrics.jev_checked }}
                </span>
              </template>
              <template v-else-if="m.latest_probe">
                {{ m.latest_probe.passed_cases }}/{{ m.latest_probe.total_cases }} 通过
              </template>
              <template v-else>—</template>
            </td>
            <td>
              <span v-if="m.drift_alerts?.length" class="gov-warn-pill">⚠ {{ m.drift_alerts[0] }}</span>
              <span v-else-if="m.status === 'retired'" class="gov-muted">历史归档（不参与新派发）</span>
              <span v-else class="gov-ok-pill">正常</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- Layer 3: Recent Canary Probe Receipts -->
    <div v-if="governance?.recent_probes?.length" class="gov-probes">
      <span class="gov-mono gov-muted">近期金丝雀体检记录：</span>
      <span
        v-for="p in governance.recent_probes.slice(0, 4)"
        :key="p.probe_id"
        class="gov-probe-chip"
        :class="p.status === 'pass' ? 'is-pass' : 'is-warn'"
      >
        {{ p.summary }}（{{ String(p.created_at || '').slice(0, 16).replace('T', ' ') }}）
      </span>
    </div>
  </section>
</template>

<script setup>
import { ref } from 'vue'
import studioApi from '../studioApi.js'
import { roleLabelZh, statusLabelZh } from '../studioModelPalette.js'

const props = defineProps({
  quest: { type: Object, default: null },
  governance: { type: Object, default: null },
})
const emit = defineEmits(['close', 'updated'])

const busy = ref('')
const errorMsg = ref('')
const okMsg = ref('')

const changeStatus = async (model, nextStatus) => {
  busy.value = model.model_key
  errorMsg.value = ''
  okMsg.value = ''
  try {
    await studioApi.updateModelLifecycle({
      model_key: model.model_key,
      status: nextStatus,
      display_name: model.display_name,
      assigned_roles: model.assigned_roles?.length ? model.assigned_roles : model.observed_roles,
    })
    okMsg.value = `已将「${model.display_name}」切换为「${statusLabelZh(nextStatus)}」（退役模型将自动从新实验勾选框隐藏，但完整保留历史画布与证据链）。`
    emit('updated')
  } catch (err) {
    errorMsg.value = err?.message || '更新模型状态失败。'
  } finally {
    busy.value = ''
  }
}

const runJevCanary = async () => {
  if (!props.quest?.quest_id) return
  busy.value = 'canary'
  errorMsg.value = ''
  okMsg.value = ''
  try {
    const res = await studioApi.runModelCanary(props.quest.quest_id, { target_key: 'typesafe-jev-sentinel' })
    okMsg.value = res?.probe?.summary || '金丝雀体检已完成。'
    emit('updated')
  } catch (err) {
    errorMsg.value = err?.message || '金丝雀体检执行失败。'
  } finally {
    busy.value = ''
  }
}
</script>

<style scoped>
.gov-panel {
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  border-left: 4px solid #3c5478;
  background: #fafaf6;
}
.gov-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.gov-title-wrap { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.gov-tag {
  font: 10.5px var(--mono);
  font-weight: 700;
  color: #1f3d68;
  background: #e4edf8;
  border: 1px solid #a6bedd;
  border-radius: 5px;
  padding: 2px 8px;
}
.gov-title { font-size: 14px; color: var(--ink); }
.gov-summary { font-size: 12px; color: var(--ink-soft); }
.gov-actions { display: flex; align-items: center; gap: 8px; }
.gov-btn { padding: 5px 11px; font-size: 12px; }
.gov-close {
  border: 1px solid #c0c4b8;
  background: #ffffff;
  border-radius: 6px;
  padding: 4px 10px;
  font-size: 12px;
  cursor: pointer;
}
.gov-alert { margin: 0; padding: 7px 11px; border-radius: 6px; font-size: 12.5px; border-left: 3px solid; }
.gov-alert--err { background: #fbeaea; border-color: #b83b32; color: #872018; }
.gov-alert--ok { background: #e8f5e9; border-color: #2c7a47; color: #194d2c; }

.gov-slots {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
}
.gov-slot-card {
  padding: 9px 10px;
  background: #ffffff;
  border: 1px solid #d1d5cb;
  border-radius: 7px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.gov-slot-top { display: flex; align-items: center; justify-content: space-between; gap: 4px; font-size: 12.5px; }
.gov-slot-desc { margin: 0; font-size: 11px; color: var(--ink-soft); line-height: 1.4; }
.gov-slot-holders { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 2px; }
.gov-holder-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 999px;
  background: #f1f3ec;
  border: 1px solid #cbd0c4;
}
.gov-holder-pill.is-probation { background: #fdf5e4; border-color: #deb168; }
.gov-holder-pill i, .gov-dot { width: 7px; height: 7px; border-radius: 50%; display: inline-block; flex: none; }

.gov-table { width: 100%; border-collapse: collapse; font-size: 12.5px; background: #ffffff; border: 1px solid #d1d5cb; }
.gov-table th, .gov-table td { padding: 7px 9px; border-bottom: 1px solid #e4e7df; text-align: left; vertical-align: middle; }
.gov-table th { background: #f2f4ec; font-weight: 700; font-size: 11.5px; color: var(--ink-soft); }
.gov-table tr.is-retired { opacity: 0.65; background: #f7f8f4; }
.gov-model-cell { display: flex; align-items: center; gap: 8px; }
.gov-select { padding: 3px 6px; border: 1px solid #bfc4b7; border-radius: 5px; font-size: 12px; background: #ffffff; }
.gov-role-tags { display: flex; flex-wrap: wrap; gap: 4px; }
.gov-role-tag { font-size: 11px; padding: 1px 6px; border-radius: 4px; background: #eef1e8; color: #364033; }
.gov-mono { font-family: var(--mono); font-size: 11.5px; }
.gov-muted { color: var(--ink-soft); font-size: 11px; }
.gov-ok-pill { font-size: 11.5px; color: #17633b; background: #e3f4ea; padding: 1px 8px; border-radius: 999px; font-weight: 600; }
.gov-warn-pill { font-size: 11.5px; color: #9a4706; background: #fdf2e0; border: 1px solid #e3b86e; padding: 1px 8px; border-radius: 999px; font-weight: 600; }

.gov-probes { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 11.5px; }
.gov-probe-chip { padding: 2px 9px; border-radius: 999px; border: 1px solid; }
.gov-probe-chip.is-pass { background: #e6f5ec; border-color: #7cc09a; color: #165b39; }
.gov-probe-chip.is-warn { background: #fdebe9; border-color: #dc8a84; color: #9e261e; }

@media (max-width: 1100px) { .gov-slots { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 640px) { .gov-slots { grid-template-columns: 1fr; } }
</style>
