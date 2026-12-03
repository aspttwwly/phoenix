<template>
  <div class="workspace-page patch-page">
    <header class="page-heading"><div><p class="page-kicker">/ patch lab</p><h1 class="page-title">{{ $t("补丁工作台") }}</h1><p class="page-description">{{ $t("把修改要求变成可审阅的提案，逐项查看模型意见。") }}</p></div><span class="mono-label">PROPOSE → REVIEW</span></header>
    <div class="patch-layout">
      <div class="patch-inputs">
        <section class="panel-accent form-panel">
          <div class="section-heading"><span class="mono-label">01 / CHANGE BRIEF</span><h2>{{ $t("说明需要的修改") }}</h2></div>
          <label for="patch-files">{{ $t("目标文件") }}<span>{{ $t("每行一个文件路径") }}</span></label>
          <textarea id="patch-files" v-model="targetFiles" :disabled="loading || reviewing" rows="3" class="path-input" :placeholder="$t(&quot;输入允许模型查看的文件路径…&quot;)"></textarea>
          <label for="patch-requirement">{{ $t("修改要求") }}<span>{{ $t("描述目标、范围与预期结果") }}</span></label>
          <textarea id="patch-requirement" v-model="requirement" :disabled="loading || reviewing" rows="6" :placeholder="$t(&quot;这次需要解决什么问题？&quot;)"></textarea>
          <div class="form-actions"><button type="button" @click="propose" :disabled="loading || reviewing || !parseFiles().length || !requirement.trim()" class="btn-ignition">{{ loading ? $t("正在生成…") : $t("生成提案") }} <span aria-hidden="true">↗</span></button><button v-if="proposal" type="button" @click="review" :disabled="loading || reviewing || !proposalText" class="btn-tech">{{ reviewing ? $t("正在复核…") : $t("请求复核") }} <span aria-hidden="true">→</span></button></div>
          <p class="support-copy">{{ $t("模型调用成功只表示收到回复。报告、对象和证据引用的核验，不等于实际测试通过或任务已验收。") }}</p>
        </section>
        <section class="execution-note panel">
          <span class="mono-label">EXECUTION BOUNDARY</span>
          <p id="patch-execution-note">{{ $t("此页提供提案和模型复核。这里的应用、实际测试和回滚入口尚未接通，暂不可用。") }}</p>
          <div class="unavailable-actions"><button v-for="action in unavailablePatchActions" :key="action.id" type="button" disabled :title="$t(action.reason)" aria-describedby="patch-execution-note" class="btn-tech">{{ $t(action.label) }}</button></div>
        </section>
      </div>
      <div class="patch-outputs">
        <section v-if="!proposal && !reviewResponse" class="panel empty-proposal"><span class="mono-label">02 / OUTPUT</span><div class="empty-diagram" aria-hidden="true"><span>01</span><i></i><span>02</span><i></i><span>03</span></div><h2>{{ $t("从一份清晰的提案开始") }}</h2><p>{{ $t("填写文件与修改要求后，模型回复会显示在这里。") }}<br>{{ $t("你可以继续请求复核，并查看每条意见的核验状态。") }}</p></section>
        <section v-if="proposal" class="panel output-panel"><header class="section-heading"><div><span class="mono-label">02 / PROPOSAL</span><h2>{{ $t("修改提案") }}</h2></div><span class="run-id" :title="proposal.run_id">{{ proposal.run_id }}</span></header>
          <article v-for="r in proposal.results" :key="r.alias" class="opinion"><div class="opinion-heading"><strong>{{ r.alias }}</strong><span class="status-tag" :class="r.ok === true ? 'call-ok' : 'call-error'">{{ r.ok === true ? $t("模型调用成功") : $t("模型调用失败") }}</span></div><pre>{{ r.output }}</pre></article>
        </section>
        <section v-if="reviewResponse" class="panel output-panel"><header class="section-heading"><div><span class="mono-label">03 / REVIEW</span><h2>{{ $t("复核意见") }}</h2></div></header>
          <div class="review-summary" role="status" aria-live="polite"><div><span :class="reviewPresentation.summary.callClass">{{ reviewPresentation.summary.callLabel }}</span><span :class="reviewPresentation.summary.className">{{ reviewPresentation.summary.label }}</span></div><p v-if="reviewPresentation.summary.reason">{{ reviewPresentation.summary.reason }}</p><small>{{ $t("以上为模型意见，实际测试和任务验收尚未完成。") }}</small></div>
          <article v-for="(r, index) in reviewPresentation.reviews" :key="`${r.alias}-${index}`" class="opinion"><div class="opinion-heading"><strong>{{ r.alias }}</strong><span :class="r.callClass">{{ r.callLabel }}</span><span :class="r.className">{{ r.label }}</span></div><p v-if="r.reason" class="opinion-reason">{{ r.reason }}</p><pre>{{ r.output }}</pre></article>
          <p v-if="!reviewPresentation.reviews.length" class="empty-review">{{ $t("未收到可展示的逐项复核报告。") }}</p>
        </section>
        <div v-if="error" class="error-notice" role="alert">{{ $t(error) }}</div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import api from '../api.js'
import { patchErrorMessage, patchReviewPresentation, unavailablePatchActions } from '../patchReviewState.js'

const targetFiles = ref('')
const requirement = ref('')
const loading = ref(false)
const reviewing = ref(false)
const proposal = ref(null)
const reviewResponse = ref(null)
const error = ref(null)

const parseFiles = () => targetFiles.value.split('\n').map((f) => f.trim()).filter(Boolean)
const proposalText = computed(() => (Array.isArray(proposal.value?.results) ? proposal.value.results : [])
  .filter((result) => result.ok === true && typeof result.output === 'string' && result.output.trim())
  .map((result) => result.output).join('\n---\n'))
const reviewPresentation = computed(() => patchReviewPresentation(reviewResponse.value))

watch([targetFiles, requirement], () => {
  proposal.value = null
  reviewResponse.value = null
  error.value = null
})

const propose = async () => {
  if (loading.value || reviewing.value || !parseFiles().length || !requirement.value.trim()) return
  loading.value = true; error.value = null
  proposal.value = null; reviewResponse.value = null
  try {
    const { data } = await api.proposePatch({ target_files: parseFiles(), requirement: requirement.value })
    proposal.value = data
  } catch (e) { error.value = patchErrorMessage(e) }
  finally { loading.value = false }
}

const review = async () => {
  if (loading.value || reviewing.value || !proposalText.value) return
  reviewing.value = true; error.value = null
  reviewResponse.value = null
  try {
    const { data } = await api.reviewPatch({ diff: proposalText.value })
    reviewResponse.value = data
  } catch (e) { error.value = patchErrorMessage(e) }
  finally { reviewing.value = false }
}
</script>

<style scoped>
.patch-layout{display:grid;grid-template-columns:minmax(0,.95fr) minmax(0,1.05fr);gap:28px;align-items:start}.patch-inputs,.patch-outputs{display:grid;gap:24px}.form-panel{padding:26px}.section-heading{display:flex;align-items:center;justify-content:space-between;gap:16px}.section-heading h2{font-size:19px;letter-spacing:-.4px;font-weight:550;margin-top:8px}.form-panel>.section-heading{margin-bottom:28px}.form-panel label{display:flex;flex-wrap:wrap;justify-content:space-between;gap:10px;align-items:center;font-size:16px;margin:22px 0 10px}.form-panel label span{font-size:14px;color:#62645e}.form-panel textarea{width:100%;border:1px solid #c2c4bc;background:#f8f8f4;padding:13px 14px;font-size:16px;line-height:1.9;resize:vertical;color:#1e1e1e}.path-input{font-family:Consolas,monospace}.form-actions{display:flex;flex-wrap:wrap;gap:10px;margin-top:22px}.support-copy{font-size:14px;color:#62645e;line-height:1.9;margin-top:22px;border-top:1px solid #c2c4bc;padding-top:18px}.execution-note{padding:24px 26px}.execution-note p{font-size:15px;color:#595b56;line-height:1.9;margin:12px 0 18px}.unavailable-actions{display:flex;flex-wrap:wrap;gap:8px}.unavailable-actions button{font-size:15px;opacity:.45;cursor:not-allowed}.output-panel{overflow:hidden}.output-panel>.section-heading{padding:24px 26px;border-bottom:1px solid #c2c4bc}.run-id{font:12px Consolas,monospace;color:#62645e;max-width:130px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.opinion{padding:22px 26px;border-bottom:1px solid #d5d7d0}.opinion:last-child{border-bottom:0}.opinion-heading{display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-size:14px}.opinion-heading strong{font-size:16px;font-weight:600;overflow-wrap:anywhere;margin-right:auto}.status-tag{padding:3px 6px;border:1px solid currentColor;font-size:13px}.call-ok{color:#397148}.call-error{color:#a33a2b}.opinion pre{font:14px/1.9 Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere;max-height:380px;overflow:auto;margin-top:16px;color:#595b56}.opinion-reason{font-size:15px;color:#595b56;line-height:1.8;margin-top:12px}.review-summary{padding:20px 26px;border-bottom:1px solid #c2c4bc;background:#f0f2e7}.review-summary>div{display:flex;flex-wrap:wrap;gap:12px;font-size:15px}.review-summary p{font-size:15px;line-height:1.8;color:#595b56;margin-top:10px}.review-summary small{display:block;font-size:13px;color:#62645e;margin-top:10px}.empty-proposal{padding:30px;min-height:360px;display:flex;flex-direction:column;align-items:flex-start;justify-content:center}.empty-proposal h2{font-size:22px;font-weight:500;letter-spacing:-.5px;margin:25px 0 12px}.empty-proposal p{font-size:15px;line-height:1.9;color:#62645e}.empty-diagram{display:flex;align-items:center;margin-top:30px;gap:12px}.empty-diagram span{display:flex;align-items:center;justify-content:center;width:40px;height:40px;border:1px solid #c2c4bc;font:15px Consolas,monospace}.empty-diagram span:first-child{background:#c4e817;border-color:#a1ba32}.empty-diagram i{display:block;width:32px;border-top:1px solid #c2c4bc}.empty-review{padding:28px 26px;font-size:15px;color:#62645e}.error-notice{padding:18px 22px;font-size:15px;line-height:1.8;border:1px solid #c57f70;background:#f8eeea;color:#963c2a}@media(max-width:900px){.patch-layout{grid-template-columns:1fr}.empty-proposal{min-height:250px}}@media(max-width:550px){.form-panel,.execution-note,.opinion{padding:20px}.form-panel label{align-items:flex-start;flex-direction:column;gap:5px}.run-id{max-width:90px}}
.section-heading{margin-bottom:0}.patch-layout>*,.patch-inputs>*,.patch-outputs>*{min-width:0}
</style>
