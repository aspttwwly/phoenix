<template>
  <section class="engineering-workspace" aria-labelledby="engineering-title">
    <div class="engineering-heading">
      <div>
        <p class="engineering-eyebrow">/ ENGINEERING <span>Fig. 03</span></p>
        <h3 id="engineering-title" class="engineering-title">{{ $t("工程工作区") }}</h3>
        <p class="engineering-intro">{{ readFailed ? $t("当前工程范围尚未核实。") : isPilot ? $t("当前为已登记的真实工程试点，只修改独立副本。") : isRegistered ? $t("当前使用内置固定合成样例。") : $t("当前任务可进行讨论、人工记录和交接。") }}{{ $t("各执行阶段单独触发。") }}</p>
      </div>
      <button class="btn-tech engineering-refresh" :disabled="loading || !!busy" :aria-busy="loading" @click="reload"><span class="refresh-symbol" :class="{ 'is-loading': loading }" aria-hidden="true">↻</span> {{ $t("刷新记录") }}</button>
    </div>
    <p class="engineering-result" :class="snapshot.engineering_result === 'passed' ? 'is-verified' : 'is-unverified'">{{ engineeringResultLabel(snapshot) }} {{ $t("· 工程记录版本") }} {{ snapshot.version ?? $t("未核实") }} {{ $t("· 生产发布未授权") }}</p>
    <p class="text-xs text-faint">{{ engineeringResearchLabel(snapshot.research_result) }} {{ $t("· 写入模式 proposal_apply（由服务应用已批准补丁）") }}</p>
    <button class="btn-tech px-3 py-1 rounded text-xs" disabled>{{ $t("代理直接写工作区：当前不可用") }}</button>
    <p v-if="archived" class="text-xs text-amber-700">{{ completionKind === 'engineering_delivery' && snapshot.engineering_result === 'passed' ? $t("工程已验收归档；仅保留服务允许的人工恢复动作，其余内容只读。") : $t("任务已归档，工程执行关闭；仍可请求服务核查已有未知作业。") }}</p>
    <p v-if="snapshot.worker?.available === false" class="text-xs text-amber-700">{{ $t("工程后台离线；已排队请求尚未运行。") }}</p>
    <details v-if="profiles.length"><summary class="text-xs text-blue-700 cursor-pointer">{{ $t("模型方案与可用性") }}</summary><p v-for="profile in profiles" :key="profile.profile_id" class="text-xs text-faint mt-2">{{ profileName(profile) }} · {{ profile.enabled === true ? $t("服务标记可用") : $t("服务标记不可用") }}<span v-if="profile.blocked_reasons?.length"> · {{ profile.blocked_reasons.map(reason => $t(reason)).join(' · ') }}</span></p></details>
    <p v-if="error" class="text-sm text-red-600" role="alert">{{ uiText(error) }}</p>
    <p v-if="notice" class="text-sm text-blue-700" role="status">{{ uiText(notice) }}</p>
    <p v-if="readFailed" class="text-xs text-amber-700">{{ $t("工程状态未核清，执行按钮保持关闭。") }}</p>
    <div v-if="uncertainAction" class="engineering-alert engineering-alert--warning">
      <p class="text-sm text-amber-700">{{ $t("这次请求是否已登记尚不确定。不会自动重试或执行下一步；可刷新核对，或使用原操作编号取回这次结果。") }}</p>
      <button class="btn-tech px-3 py-1.5 rounded text-sm" :disabled="!!busy || disabled || (archived && uncertainAction.action !== 'resolve_unknown' && (completionKind !== 'engineering_delivery' || uncertainAction.action !== 'rollback'))" @click="retryUncertain">{{ $t("原样核对这一次请求") }}</button>
    </div>
    <ul v-if="snapshot.blocked_reasons?.length" class="engineering-blockers"><li v-for="(reason, index) in snapshot.blocked_reasons" :key="index" class="text-xs text-amber-700 whitespace-pre-wrap">{{ isPilot && reason === 'gate_blocked' ? $t("计划待批准。请先在下方“计划版本与审批”核对范围；批准计划后仍需单独准备副本和运行检查。") : !isRegistered && ['gate_blocked', 'pilot_scope_required', 'sample_scope_required'].includes(reason) ? adapterNotice : engineeringBlockerLabel(reason) }}</li></ul>
    <p v-if="engineeringHasPendingJob(snapshot)" class="engineering-pending text-amber-700">{{ $t("当前动作尚未结束或结果未知；后续工程按钮关闭，保留现场等待核查。") }}</p>

    <details class="engineering-stage" :open="!snapshot.workspace">
      <summary class="engineering-stage-summary"><span class="engineering-stage-number">01</span><span class="engineering-stage-name"><span>WORKSPACE</span><strong>{{ $t("隔离工作区") }}</strong></span><span class="engineering-stage-count">{{ snapshot.workspace ? $t("基线已登记") : $t("等待准备") }}</span></summary>
      <div class="engineering-stage-body">
      <p v-if="!isRegistered" class="text-sm text-amber-700" role="status">{{ adapterNotice }}</p>
      <p v-if="isPilot" class="text-xs text-faint">{{ adapterId === 'mr_ex03_v1' ? $t("承接 EX02 已验收副本，修复 EX03 待买意图与参数版本混用。仅允许修改平铺副本 execute.py 的 run_day 函数体；保留全部 EX01、EX02 回归，原项目与历史结果保持原样。") : adapterId === 'mr_ex02_v1' ? $t("承接 EX01 已验收副本，修复 EX02 复权价格基准。仅允许修改平铺副本 execute.py 的 run_day 函数体；冻结入场因子记账单位，不推算真实送转股、分红或股数变化。") : adapterId === 'mr_ex01_v1' ? $t("修复 EX01 开盘资金时序，仅允许修改独立副本 execute.py 的 run_day 函数体。固定合成检查不读取真实行情；复权、参数换版等其他缺陷仍单独保留。") : $t("加固研究证据清单路径校验。原项目由原控制器负责；仅在本项目内复制登记的工程代码和固定测试，不复制行情或凭据。允许修改 relative_hashes，回测不适用。") }}</p>
      <p v-else-if="isRegistered" class="text-xs text-faint">{{ adapterNotice }}</p>
      <details v-if="isPilot && snapshot.pilot_spec"><summary class="text-sm text-blue-700 cursor-pointer">{{ $t("试点需求、源文件、允许范围与固定检查") }}</summary><pre class="engineering-text mt-2">{{ pretty(snapshot.pilot_spec) }}</pre></details>
      <button v-if="isRegistered" class="btn-tech px-3 py-2 rounded text-sm" :disabled="!can('prepare_workspace') || !adapterId" @click="submit('prepare_workspace', { adapter_id: adapterId })">{{ isPilot ? $t("准备真实项目独立副本") : $t("准备样例隔离区") }}</button>
      <details v-if="snapshot.workspace"><summary class="text-sm text-blue-700 cursor-pointer">{{ $t("隔离区、基线与批准绑定") }}</summary><pre class="engineering-text mt-2">{{ pretty({ workspace: snapshot.workspace, approval_binding: snapshot.approval_binding }) }}</pre></details>
      </div>
    </details>
    <details class="engineering-stage" :open="selectedProposal?.status === 'pending' && !selectedProposal?.stale">
      <summary class="engineering-stage-summary"><span class="engineering-stage-number">02</span><span class="engineering-stage-name"><span>PROPOSAL & APPROVAL</span><strong>{{ $t("提议与批准") }}</strong></span><span class="engineering-stage-count">{{ snapshot.proposals.length }} {{ $t("个提议") }}</span></summary>
      <div class="engineering-stage-body">
      <div class="engineering-proposal-layout">
        <div class="engineering-authoring">
      <label class="block text-sm text-soft">{{ $t("实施提议使用的模型方案") }}<select v-model="proposalProfileId" class="engineering-field mt-1" :disabled="!writeReady"><option value="">{{ $t("请选择方案") }}</option><option v-for="profile in proposalProfiles" :key="profile.profile_id" :value="profile.profile_id" :disabled="profile.enabled !== true">{{ profileName(profile) }}{{ profile.enabled !== true ? $t("（不可用）") : '' }}</option></select></label>
      <label class="block text-sm text-soft">{{ $t("给模型的提议要求") }}<textarea v-model="proposalInstruction" class="engineering-field mt-1" rows="3" :disabled="!writeReady" :placeholder="$t(&quot;仅提出补丁；服务不会自动应用。&quot;)"></textarea></label>
      <button class="btn-tech px-3 py-2 rounded text-sm" :disabled="!can('request_model_proposal') || !enabledProfile(proposalProfiles, proposalProfileId) || !proposalInstruction.trim()" @click="submit('request_model_proposal', { profile_id: proposalProfileId, instruction: proposalInstruction.trim() })">{{ $t("请求模型提议（不应用）") }}</button>
      <details>
        <summary class="text-sm text-blue-700 cursor-pointer">{{ $t("手工登记补丁提议") }}</summary>
        <p class="text-xs text-faint mt-2">{{ $t("手工文本仅作为提议保存，服务仍须核对范围、基线和批准；不能以文本声明已应用或已通过。") }}</p>
        <label class="block text-sm text-soft mt-2">{{ $t("补丁正文") }}<textarea v-model="patchText" class="engineering-field mt-1" rows="8" :disabled="!writeReady"></textarea></label>
        <label class="block text-sm text-soft mt-2">{{ $t("关联的问题编号（每行一项，可选）") }}<textarea v-model="linkedFindingIds" class="engineering-field mt-1" rows="2" :disabled="!writeReady"></textarea></label>
        <button class="btn-tech px-3 py-2 rounded text-sm mt-2" :disabled="!can('create_proposal') || !currentDelivery || !patchText.trim()" @click="submit('create_proposal', { patch_text: patchText.trim(), base_delivery_id: snapshot.current_delivery_id, source: 'manual', linked_finding_ids: splitLines(linkedFindingIds) })">{{ $t("登记针对当前交付的提议") }}</button>
      </details>
        </div>
        <div class="engineering-approval">
      <label class="block text-sm text-soft">{{ $t("核对的补丁提议") }}<select v-model="proposalId" class="engineering-field mt-1" :disabled="!!busy"><option value="">{{ $t("请选择提议") }}</option><option v-for="proposal in snapshot.proposals || []" :key="proposal.proposal_id" :value="proposal.proposal_id">{{ proposal.proposal_id }} · {{ proposal.status }}{{ proposal.stale ? $t(" · 已过期") : '' }}</option></select></label>
      <div v-if="selectedProposal" class="engineering-record engineering-diff-review space-y-2">
        <p class="text-xs text-faint break-all">{{ $t("基线交付：") }}{{ selectedProposal.base_delivery_id }} {{ $t("· 提议哈希：") }}{{ selectedProposal.proposal_hash || $t("缺失") }} {{ $t("· 补丁哈希：") }}{{ selectedProposal.patch_hash || $t("缺失") }}</p>
        <p v-if="selectedProposal.stale" class="text-xs text-amber-700">{{ $t("提议已过期，不能沿用批准。") }}</p>
        <pre v-if="proposalPatch" class="engineering-text">{{ proposalPatch }}</pre>
        <p v-else class="text-xs text-amber-700">{{ $t("未取得与提议绑定的完整补丁正文，批准按钮关闭。") }}</p>
        <details><summary class="text-xs text-blue-700 cursor-pointer">{{ $t("完整提议及批准记录") }}</summary><pre class="engineering-text mt-2">{{ pretty(selectedProposal) }}</pre></details>
      </div>
      <label class="block text-sm text-soft">{{ $t("批准或否决理由") }}<textarea v-model="proposalReason" class="engineering-field mt-1" rows="2" :disabled="!writeReady"></textarea></label>
      <div class="engineering-approval-actions">
        <button class="btn-tech px-3 py-2 rounded text-sm" :disabled="!can('approve_proposal') || !selectedProposal || selectedProposal.stale || selectedProposal.status !== 'pending' || !proposalPatch || !proposalReason.trim()" @click="submit('approve_proposal', { proposal_id: proposalId, reason: proposalReason.trim() })">{{ $t("批准当前提议（不应用）") }}</button>
        <button class="btn-tech px-3 py-2 rounded text-sm" :disabled="!can('reject_proposal') || !selectedProposal || selectedProposal.status !== 'pending' || !proposalReason.trim()" @click="submit('reject_proposal', { proposal_id: proposalId, reason: proposalReason.trim() })">{{ $t("否决当前提议") }}</button>
        <button class="btn-ignition px-3 py-2 rounded text-sm" :disabled="!can('apply_proposal') || !selectedProposal || selectedProposal.stale || selectedProposal.status !== 'approved'" @click="submit('apply_proposal', { proposal_id: proposalId })">{{ $t("应用已批准提议（不自动测试）") }}</button>
      </div>        </div>
      </div>
      </div>
    </details>
    <details class="engineering-stage" :open="snapshot.validations.some((item) => item.stale || item.status === 'failed')">
      <summary class="engineering-stage-summary"><span class="engineering-stage-number">03</span><span class="engineering-stage-name"><span>VALIDATION</span><strong>{{ isPilot ? $t("固定工程检查") : isRegistered ? $t("测试与固定回测") : $t("工程检查（待登记适配）") }}</strong></span><span class="engineering-stage-count">{{ snapshot.validations.length }} {{ $t("条验证") }}</span></summary>
      <div class="engineering-stage-body">
      <div class="engineering-validation-layout">
        <div class="engineering-test">
      <p class="text-xs text-faint break-all">{{ $t("当前固定交付：") }}{{ snapshot.current_delivery_id || $t("尚未建立") }}</p>
      <details v-if="currentDelivery"><summary class="text-sm text-blue-700 cursor-pointer">{{ $t("当前交付、代码／数据／配置／环境指纹") }}</summary><pre class="engineering-text mt-2">{{ pretty(currentDelivery) }}</pre></details>
      <button class="btn-tech px-3 py-2 rounded text-sm" :disabled="!can('run_tests') || !currentDelivery || currentDelivery.stale" @click="submit('run_tests', { delivery_id: snapshot.current_delivery_id })">{{ $t("只运行当前交付的测试") }}</button>
        </div>
        <div v-if="isPilot" class="engineering-experiment">
          <p class="text-sm text-soft">{{ $t("回测不适用") }}</p>
          <p class="text-xs text-faint">{{ adapterId === 'mr_ex03_v1' ? $t("EX03 固定合成意图版本检查，并保留全部 EX01 时序与 EX02 复权检查。结果仅适用于当前独立工程交付；真实特征接入、公司行动和研究回测仍待单独验证。") : adapterId === 'mr_ex02_v1' ? $t("EX02 固定合成复权检查，并保留全部 EX01 时序检查。结果只适用于当前归一化记账副本；真实公司行动和研究回测仍待单独验证。") : adapterId === 'mr_ex01_v1' ? $t("EX01 固定合成时序检查；只证明当前副本的开盘资金因果修复。其他执行缺陷及原策略研究结论仍按原验收记录保留。") : $t("纯工程清单校验，不运行研究计算。固定检查包含原 7 项工程测试及 23 项规范检查。") }}{{ $t("缺少日志、版本或原生隔离证据时不能通过。") }}</p>
        </div>
        <div v-else-if="isRegistered" class="engineering-experiment">
      <label class="block text-sm text-soft">{{ $t("登记固定实验方法的理由") }}<textarea v-model="experimentReason" class="engineering-field mt-1" rows="2" :disabled="!writeReady"></textarea></label>
      <button class="btn-tech px-3 py-2 rounded text-sm" :disabled="!can('register_experiment') || !experimentReason.trim()" @click="submit('register_experiment', { method_id: 'fixed_prices_costs_v1', reason: experimentReason.trim() })">{{ $t("登记固定价格与费用方法（不回测）") }}</button>
      <label class="block text-sm text-soft">{{ $t("本轮回测使用的实验登记") }}<select v-model="experimentId" class="engineering-field mt-1" :disabled="!writeReady"><option value="">{{ $t("请选择已登记实验") }}</option><option v-for="experiment in snapshot.experiments || []" :key="experiment.experiment_id" :value="experiment.experiment_id">{{ experiment.experiment_id }}{{ experiment.stale ? $t(" · 已过期") : '' }}</option></select></label>
      <details v-if="selectedExperiment"><summary class="text-xs text-blue-700 cursor-pointer">{{ $t("核对固定实验方法") }}</summary><pre class="engineering-text mt-2">{{ pretty(selectedExperiment) }}</pre></details>
      <button class="btn-tech px-3 py-2 rounded text-sm" :disabled="!can('run_backtest') || !currentDelivery || currentDelivery.stale || !selectedExperiment || selectedExperiment.stale" @click="submit('run_backtest', { delivery_id: snapshot.current_delivery_id, experiment_id: experimentId })">{{ $t("只运行本轮固定方法回测") }}</button>
        </div>
        <div v-else class="engineering-experiment"><p class="text-xs text-faint">{{ $t("登记执行适配后，这里会显示该项目的检查与回测要求。当前没有开放工程执行。") }}</p></div>
      </div>
      <div class="engineering-evidence-list">
      <article v-for="validation in snapshot.validations || []" :key="validation.validation_id" class="engineering-record space-y-1">
        <p class="text-sm text-soft">{{ validation.kind === 'tests' ? $t("测试") : validation.kind === 'backtest' ? $t("回测") : validation.kind }} · {{ engineeringEvidenceLabel(validation) }}</p>
        <p class="text-xs text-faint break-all">{{ validation.validation_id }} {{ $t("· 固定交付") }} {{ validation.delivery_id }}</p>
        <p v-if="validation.stale_reasons?.length" class="text-xs text-amber-700">{{ validation.stale_reasons.join('；') }}</p>
        <details><summary class="text-xs text-blue-700 cursor-pointer">{{ $t("命令、指纹、日志与结果证据") }}</summary><pre class="engineering-text mt-2">{{ pretty(validation) }}</pre></details>
      </article>      </div>
      </div>
    </details>
    <details class="engineering-stage" :open="snapshot.findings.some((item) => item.status !== 'resolved')">
      <summary class="engineering-stage-summary"><span class="engineering-stage-number">04</span><span class="engineering-stage-name"><span>REVIEW & REWORK</span><strong>{{ $t("独立复核与返工") }}</strong></span><span class="engineering-stage-count">{{ snapshot.findings.length }} {{ $t("个问题") }}</span></summary>
      <div class="engineering-stage-body">
      <label class="block text-sm text-soft">{{ $t("独立复核方案") }}<select v-model="reviewProfileId" class="engineering-field mt-1" :disabled="!writeReady"><option value="">{{ $t("请选择方案") }}</option><option v-for="profile in reviewProfiles" :key="profile.profile_id" :value="profile.profile_id" :disabled="profile.enabled !== true">{{ profileName(profile) }}{{ profile.enabled !== true ? $t("（不可用）") : '' }}</option></select></label>
      <button class="btn-tech px-3 py-2 rounded text-sm" :disabled="!can('request_review') || !currentDelivery || currentDelivery.stale || !enabledProfile(reviewProfiles, reviewProfileId)" @click="submit('request_review', { delivery_id: snapshot.current_delivery_id, profile_id: reviewProfileId })">{{ $t("独立复核当前固定交付") }}</button>
      <article v-for="review in snapshot.reviews || []" :key="review.review_id" class="engineering-record space-y-1">
        <p class="text-sm text-soft">{{ engineeringEvidenceLabel(review) }} · {{ review.review_id }}</p>
        <p class="text-xs text-faint break-all">{{ $t("固定交付") }} {{ review.delivery_id }} · {{ displayTime(review.created_at) }}</p>
        <details><summary class="text-xs text-blue-700 cursor-pointer">{{ $t("复核原文、结构化结论与依赖") }}</summary><pre class="engineering-text mt-2">{{ pretty(review) }}</pre></details>
      </article>
      <article v-for="finding in snapshot.findings || []" :key="finding.finding_id" class="engineering-record engineering-finding space-y-1">
        <p class="text-sm text-soft">{{ finding.finding_id }} · {{ finding.severity || $t("严重性未登记") }} · {{ findingStatusLabel(finding.status) }}</p>
        <p class="engineering-finding-title">{{ finding.title || finding.description }}</p>
        <details><summary>{{ $t("问题详情与证据引用") }}</summary><pre class="engineering-text">{{ pretty(finding) }}</pre></details>
      </article>
      <label class="block text-sm text-soft">{{ $t("返工针对的复核") }}<select v-model="reworkReviewId" class="engineering-field mt-1" :disabled="!writeReady"><option value="">{{ $t("请选择复核") }}</option><option v-for="review in snapshot.reviews || []" :key="review.review_id" :value="review.review_id">{{ review.review_id }} · {{ engineeringEvidenceLabel(review) }}</option></select></label>
      <label class="block text-sm text-soft">{{ $t("返工理由") }}<textarea v-model="reworkReason" class="engineering-field mt-1" rows="2" :disabled="!writeReady"></textarea></label>
      <div v-for="finding in reworkFindings" :key="finding.finding_id" class="engineering-record space-y-2">
        <p class="text-xs text-soft">{{ $t("逐项回复") }} {{ finding.finding_id }}</p>
        <label v-if="canSupplementEvidence" class="block text-xs text-soft">{{ $t("返工内容") }}<select v-model="findingResponses[finding.finding_id].resolution_kind" class="engineering-field mt-1" :disabled="!writeReady"><option value="code_change">{{ $t("修改代码后重测") }}</option><option value="additional_evidence">{{ $t("补充证据，代码保持不变") }}</option></select></label>
        <p v-if="canSupplementEvidence && findingResponses[finding.finding_id].resolution_kind === 'additional_evidence'" class="text-xs text-faint">{{ $t("本次回复后仍须重新测试，并由独立复核明确关闭问题；人工回复不会直接通过验收。") }}</p>
        <select v-model="findingResponses[finding.finding_id].status" class="engineering-field" :disabled="!writeReady"><option value="fixed">{{ canSupplementEvidence && findingResponses[finding.finding_id].resolution_kind === 'additional_evidence' ? $t("报告证据已补齐（待核验）") : $t("报告已修复（待核验）") }}</option><option value="disputed">{{ $t("存在争议") }}</option><option value="needs_decision">{{ $t("需要决策") }}</option></select>
        <textarea v-model="findingResponses[finding.finding_id].explanation" class="engineering-field" rows="2" :disabled="!writeReady" :placeholder="$t(&quot;说明改动或分歧；不会直接把问题标为已闭合。&quot;)"></textarea>
      </div>
      <button class="btn-tech px-3 py-2 rounded text-sm" :disabled="!can('request_rework') || !reworkReviewId || !reworkReason.trim() || reworkFindings.some((item) => !findingResponses[item.finding_id]?.explanation?.trim())" @click="requestRework">{{ $t("登记逐项返工（不自动修改或重测）") }}</button>
      </div>
    </details>
    <details class="engineering-stage" :open="snapshot.acceptances.length > 0">
      <summary class="engineering-stage-summary"><span class="engineering-stage-number">05</span><span class="engineering-stage-name"><span>ACCEPTANCE</span><strong>{{ $t("逐项工程验收") }}</strong></span><span class="engineering-stage-count">{{ snapshot.acceptances.length }} {{ $t("份验收") }}</span></summary>
      <div class="engineering-stage-body">
      <p class="text-xs text-faint">{{ $t("只有服务核验当前交付、测试／回测、独立复核和逐项标准后，工程结果才可通过。模型调用或某项作业结束均不等于验收。") }}</p>
      <label class="block text-sm text-soft">{{ $t("工程验收方案") }}<select v-model="acceptanceProfileId" class="engineering-field mt-1" :disabled="!writeReady"><option value="">{{ $t("请选择方案") }}</option><option v-for="profile in acceptanceProfiles" :key="profile.profile_id" :value="profile.profile_id" :disabled="profile.enabled !== true">{{ profileName(profile) }}{{ profile.enabled !== true ? $t("（不可用）") : '' }}</option></select></label>
      <button class="btn-ignition px-3 py-2 rounded text-sm" :disabled="!can('request_acceptance') || !currentDelivery || currentDelivery.stale || !enabledProfile(acceptanceProfiles, acceptanceProfileId)" @click="submit('request_acceptance', { delivery_id: snapshot.current_delivery_id, profile_id: acceptanceProfileId })">{{ $t("请求逐项工程验收（不发布）") }}</button>
      <article v-for="acceptance in snapshot.acceptances || []" :key="acceptance.acceptance_id" class="engineering-record space-y-1"><p class="text-sm text-soft">{{ engineeringEvidenceLabel(acceptance) }} · {{ acceptance.acceptance_id }}</p><p class="text-xs text-faint break-all">{{ $t("固定交付") }} {{ acceptance.delivery_id }}</p><details><summary class="text-xs text-blue-700 cursor-pointer">{{ $t("逐项标准、证据与验收结论") }}</summary><pre class="engineering-text mt-2">{{ pretty(acceptance) }}</pre></details></article>
      <details>
        <summary class="text-sm text-blue-700 cursor-pointer">{{ $t("恢复到已登记交付") }}</summary>
        <p class="text-xs text-faint mt-2">{{ $t("恢复会撤销当前工程通过，之后必须重新测试、复核和验收。它是单独的受控动作，不会清理其它用户工作区。") }}</p>
        <select v-model="rollbackDeliveryId" class="engineering-field mt-2" :disabled="!rollbackWriteReady"><option value="">{{ $t("请选择已登记交付") }}</option><option v-for="delivery in snapshot.deliveries || []" :key="delivery.delivery_id" :value="delivery.delivery_id">{{ delivery.delivery_id }}</option></select>
        <textarea v-model="rollbackReason" class="engineering-field mt-2" rows="2" :disabled="!rollbackWriteReady" :placeholder="$t(&quot;说明恢复理由。&quot;)"></textarea>
        <button class="btn-tech px-3 py-2 rounded text-sm mt-2" :disabled="!can('rollback') || !rollbackDeliveryId || !rollbackReason.trim()" @click="submit('rollback', { delivery_id: rollbackDeliveryId, reason: rollbackReason.trim() })">{{ $t("请求恢复选定交付") }}</button>
      </details>
      </div>
    </details>
    <section class="engineering-runs">
      <div class="engineering-runs-heading"><div><p class="engineering-eyebrow">/ RUNS & EVIDENCE</p><h4>{{ $t("工程作业与证据") }}</h4></div><span>{{ snapshot.jobs.length.toString().padStart(2, '0') }}</span></div>
      <details v-for="job in (snapshot.jobs || []).slice().reverse().slice(0, 30)" :key="job.job_id" class="engineering-job" :class="canResolveEngineeringUnknown(job) ? 'is-unknown' : ''" :open="canResolveEngineeringUnknown(job) || ['queued', 'running', 'cancel_requested'].includes(job.status)">
        <summary class="engineering-job-summary"><span>{{ engineeringActionLabel(job.action) }}</span><strong>{{ job.resolved_at ? $t("已封存 · 历史结果未知") : engineeringStatusLabel(job.status) }}</strong></summary>
        <div class="engineering-job-body">
        <p class="text-xs text-faint break-all">{{ job.job_id }} · {{ job.run_id || $t("尚无执行编号") }} · {{ displayTime(job.updated_at || job.created_at) }}</p>
        <p v-if="job.reason" class="text-xs text-amber-700 whitespace-pre-wrap">{{ job.reason }}</p>
        <p v-if="['dispatch_unknown', 'state_unknown'].includes(job.status)" class="text-xs text-amber-700">{{ $t("可能已经发生外部操作；保留现场，不自动重发或接管。") }}</p>
        <div v-if="canResolveEngineeringUnknown(job)" class="space-y-2">
          <p class="text-xs text-amber-700">{{ $t("可请求服务核查受管进程及隔离区；仍在运行、仍在排队或无法确认停止时，服务会继续阻断，不接受客户端自述代替证明。") }}</p>
          <label class="block text-xs text-soft">{{ $t("核查说明") }}<textarea v-model="unknownReasons[job.job_id]" class="engineering-field mt-1" rows="2" :disabled="!resolutionReady"></textarea></label>
          <button class="btn-tech px-3 py-1.5 rounded text-xs" :disabled="!resolutionReady || !unknownReasons[job.job_id]?.trim()" @click="resolveJob(job)">{{ $t("请求服务核查并封存本轮（不重跑）") }}</button>
        </div>
        <p v-if="job.resolved_at" class="text-xs text-faint">{{ $t("本轮未知结果已在") }} {{ displayTime(job.resolved_at) }} {{ $t("核查封存；历史状态保留，不代表旧操作成功或已经重跑。") }}</p>
        <details><summary class="text-xs text-blue-700 cursor-pointer">{{ $t("查看本次动作与证据") }}</summary><pre class="engineering-text mt-2">{{ pretty(job) }}</pre></details>
        </div>
      </details>
      <p v-if="!snapshot.jobs?.length" class="text-xs text-faint">{{ $t("尚无工程作业；浏览面板不会自动启动执行。") }}</p>
      <button class="btn-tech px-3 py-1.5 rounded text-sm" :disabled="loading || !!busy" @click="prepareHandoff">{{ $t("生成工程交接预览") }}</button>
      <template v-if="handoff"><a :href="handoffUrl" :download="`ENGINEERING_HANDOFF_${taskId}.md`" class="text-sm text-blue-700 underline ml-3">{{ $t("下载工程交接") }}</a><pre class="engineering-text">{{ handoff.markdown }}</pre></template>
      <details v-if="events.length"><summary class="text-sm text-blue-700 cursor-pointer">{{ $t("最近工程事件") }}</summary><article v-for="event in events.slice(-15)" :key="event.seq" class="engineering-record mt-2"><p class="text-xs text-faint">#{{ event.seq }} · {{ event.event_type }} · {{ displayTime(event.created_at) }}</p><pre class="engineering-text mt-1">{{ pretty(event.payload) }}</pre></article></details>
    </section>
  </section>
</template>

<script setup>
import { t } from '../i18n.js'
import { uiText } from '../taskBoardState.js'

import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import engineeringApi from '../engineeringApi.js'
import { canResolveEngineeringUnknown, engineeringActionLabel, engineeringAdapterId, engineeringBlockerLabel, engineeringCanAction, engineeringCanSupplementEvidence, engineeringEvidenceLabel, engineeringHasPendingJob,
  engineeringResearchLabel, engineeringResultLabel, engineeringStatusLabel, findingStatusLabel,
  publicEngineeringProfiles, validEngineeringSnapshot } from '../engineeringState.js'
import { mergeConversationEvents } from '../conversationState.js'
import { displayTime, splitLines, taskErrorText } from '../taskBoardState.js'

const props = defineProps({ taskId: { type: String, required: true }, taskVersion: { type: Number, default: 0 }, completionKind: { type: String, default: '' }, archived: Boolean, disabled: Boolean })
const emit = defineEmits(['updated'])
const emptyState = () => ({ proposals: [], deliveries: [], experiments: [], validations: [], reviews: [], findings: [], acceptances: [], jobs: [], allowed_actions: [], blocked_reasons: [] })
const snapshot = ref(emptyState())
const profiles = ref([])
const loading = ref(false)
const busy = ref('')
const error = ref('')
const notice = ref('')
const readFailed = ref(true)
const uncertainAction = ref(null)
const proposalId = ref('')
const patchText = ref('')
const linkedFindingIds = ref('')
const proposalReason = ref('')
const proposalInstruction = ref('')
const proposalProfileId = ref('')
const reviewProfileId = ref('')
const acceptanceProfileId = ref('')
const experimentReason = ref('')
const experimentId = ref('')
const reworkReviewId = ref('')
const reworkReason = ref('')
const findingResponses = ref({})
const rollbackDeliveryId = ref('')
const rollbackReason = ref('')
const unknownReasons = ref({})
const handoff = ref(null)
const handoffUrl = ref('')
const events = ref([])
const cursor = ref(0)
let live = true
let generation = 0
let reading = null
let timer = null

const pretty = (value) => JSON.stringify(value, null, 2)
const profileName = (profile) => t(profile.label || profile.profile_id)
const proposalProfiles = computed(() => publicEngineeringProfiles(profiles.value, 'implementer'))
const reviewProfiles = computed(() => publicEngineeringProfiles(profiles.value, 'reviewer'))
const acceptanceProfiles = computed(() => publicEngineeringProfiles(profiles.value, 'acceptor'))
const enabledProfile = (items, identifier) => items.some((item) => item.profile_id === identifier && item.enabled === true)
const currentDelivery = computed(() => snapshot.value.deliveries.find((item) => item.delivery_id === snapshot.value.current_delivery_id))
const adapterId = computed(() => engineeringAdapterId(snapshot.value))
const isPilot = computed(() => ['research_integrity_pilot_v1', 'mr_ex01_v1', 'mr_ex02_v1', 'mr_ex03_v1'].includes(adapterId.value))
const isRegistered = computed(() => adapterId.value !== null && !readFailed.value)
const adapterNotice = computed(() => t(snapshot.value.adapter_notice || snapshot.value.unsupported_reason
  || (snapshot.value.adapter_status === 'not_planned' ? t("请先保存任务计划，核对范围并明确批准。")
    : adapterId.value === 'recoverable_sample_v1' ? t("这是内置固定合成样例，不会加载用户原项目中同名的 strategy.py；检查结果仅适用于该样例。")
      : t("当前计划尚未登记匹配的工程执行适配。讨论、人工记录与交接仍可使用。"))))
const selectedProposal = computed(() => snapshot.value.proposals.find((item) => item.proposal_id === proposalId.value))
const proposalPatch = computed(() => typeof selectedProposal.value?.patch_text === 'string' ? selectedProposal.value.patch_text : '')
const selectedExperiment = computed(() => snapshot.value.experiments.find((item) => item.experiment_id === experimentId.value))
const reworkFindings = computed(() => {
  const review = snapshot.value.reviews.find((item) => item.review_id === reworkReviewId.value)
  if (!review) return []
  const embedded = (Array.isArray(review.findings) ? review.findings : []).filter((item) => item && typeof item === 'object' && item.finding_id)
  return embedded.length ? embedded : snapshot.value.findings.filter((item) => item.review_id === review.review_id)
})
const canSupplementEvidence = computed(() => engineeringCanSupplementEvidence(snapshot.value, reworkReviewId.value))
const writeReady = computed(() => isRegistered.value && !props.disabled && !props.archived && !busy.value && !loading.value && !readFailed.value && !uncertainAction.value)
const rollbackWriteReady = computed(() => isRegistered.value && !props.disabled && !busy.value && !loading.value && !readFailed.value && !uncertainAction.value && (!props.archived || (props.completionKind === 'engineering_delivery' && snapshot.value.engineering_result === 'passed')))
const resolutionReady = computed(() => !props.disabled && !busy.value && !loading.value && !readFailed.value && !uncertainAction.value)
const can = (action) => (action === 'rollback' ? rollbackWriteReady.value : writeReady.value) && engineeringCanAction(snapshot.value, action)
const clearHandoff = () => { if (handoffUrl.value) URL.revokeObjectURL(handoffUrl.value); handoffUrl.value = ''; handoff.value = null }
const choose = () => {
  if (!snapshot.value.proposals.some((item) => item.proposal_id === proposalId.value)) proposalId.value = snapshot.value.proposals.at(-1)?.proposal_id || ''
  if (!snapshot.value.experiments.some((item) => item.experiment_id === experimentId.value)) experimentId.value = snapshot.value.experiments.at(-1)?.experiment_id || ''
  if (!snapshot.value.reviews.some((item) => item.review_id === reworkReviewId.value)) reworkReviewId.value = snapshot.value.reviews.at(-1)?.review_id || ''
  for (const [items, choice, recorded] of [[proposalProfiles.value, proposalProfileId, null],
    [reviewProfiles.value, reviewProfileId, snapshot.value.reviews.at(-1)?.profile_id],
    [acceptanceProfiles.value, acceptanceProfileId, snapshot.value.acceptances.at(-1)?.profile_id]]) {
    if (!items.some((item) => item.profile_id === choice.value)) choice.value = items.find((item) => item.profile_id === recorded)?.profile_id
      || items.find((item) => item.enabled === true)?.profile_id || ''
  }
}
watch(reworkFindings, (items) => {
  for (const item of items) if (!findingResponses.value[item.finding_id]) findingResponses.value[item.finding_id] = { status: 'fixed', explanation: '', resolution_kind: 'code_change' }
}, { immediate: true })

const read = async ({ initial = false } = {}) => {
  if (!live || !props.taskId || reading) return
  const taskId = props.taskId; const turn = generation; const controller = new AbortController()
  reading = controller
  if (initial) loading.value = true
  try {
    const page = await engineeringApi.events(taskId, cursor.value, { signal: controller.signal })
    const state = await engineeringApi.task(taskId, { signal: controller.signal })
    if (!live || controller.signal.aborted || turn !== generation || taskId !== props.taskId) return
    if (!validEngineeringSnapshot(state, taskId)) throw new Error('未取得完整工程状态，执行按钮保持关闭。')
    if (snapshot.value.task_id === taskId && state.version < snapshot.value.version) return
    if (handoff.value && snapshot.value.version !== state.version) clearHandoff()
    snapshot.value = state
    const listed = Array.isArray(state.profiles) ? state.profiles : await engineeringApi.profiles({ signal: controller.signal })
    if (!live || controller.signal.aborted || turn !== generation || taskId !== props.taskId) return
    if (!Array.isArray(listed)) throw new Error('模型方案列表无法核验，执行按钮保持关闭。')
    profiles.value = listed
    events.value = mergeConversationEvents(events.value, page?.events)
    if (Number.isSafeInteger(page?.next_seq) && page.next_seq >= cursor.value) cursor.value = page.next_seq
    readFailed.value = false; choose()
    if (Number.isSafeInteger(state.task_version) && state.task_version > props.taskVersion) emit('updated', { taskId, taskVersion: state.task_version })
  } catch (failure) {
    if (live && turn === generation && !controller.signal.aborted) { readFailed.value = true; error.value = () => (taskErrorText(failure)) }
  } finally {
    if (reading === controller) { reading = null; if (live && turn === generation) loading.value = false }
  }
}
const reload = () => { error.value = ''; return read({ initial: true }) }
const refreshAfterWrite = async () => { if (reading) { reading.abort(); reading = null }; await read({ initial: true }) }
const perform = async (pending) => {
  if (busy.value) return
  busy.value = pending.label; error.value = ''; notice.value = ''
  try {
    const result = await pending.operation()
    if (!live) return
    uncertainAction.value = null
    notice.value = () => (t("{p0}请求已登记{p1}。仅以工程记录中的固定交付与证据判断结果。", { p0: uiText(pending.label), p1: result?.replayed ? t('（同一次操作）') : '' }))
    await refreshAfterWrite()
  } catch (failure) {
    if (!live) return
    error.value = () => (taskErrorText(failure))
    if (failure.uncertain) uncertainAction.value = pending
    if (failure.status === 409) await refreshAfterWrite()
  } finally { if (live) busy.value = '' }
}
const submit = (action, payload) => {
  if (!can(action)) return
  const taskId = props.taskId
  const body = { action, payload: JSON.parse(JSON.stringify(payload)), expected_version: snapshot.value.version }
  const idempotencyKey = globalThis.crypto.randomUUID()
  perform({ action, label: () => engineeringActionLabel(action), operation: () => engineeringApi.command(taskId, body, { idempotencyKey }) })
}
const requestRework = () => submit('request_rework', { review_id: reworkReviewId.value, reason: reworkReason.value.trim(),
  finding_responses: reworkFindings.value.map((item) => ({ finding_id: item.finding_id, status: findingResponses.value[item.finding_id].status, explanation: findingResponses.value[item.finding_id].explanation.trim(),
    ...(canSupplementEvidence.value && findingResponses.value[item.finding_id].resolution_kind === 'additional_evidence' ? { resolution_kind: 'additional_evidence' } : {}) })) })
const resolveJob = (job) => {
  if (!resolutionReady.value || !canResolveEngineeringUnknown(job) || !unknownReasons.value[job.job_id]?.trim()) return
  const body = { expected_version: snapshot.value.version, reason: unknownReasons.value[job.job_id].trim() }
  const idempotencyKey = globalThis.crypto.randomUUID()
  perform({ action: 'resolve_unknown', label: '核查未知工程作业', operation: () => engineeringApi.resolve(job.job_id, body, { idempotencyKey }) })
}
const retryUncertain = () => { if (uncertainAction.value && !busy.value && !props.disabled && (!props.archived || uncertainAction.value.action === 'resolve_unknown' || (props.completionKind === 'engineering_delivery' && uncertainAction.value.action === 'rollback'))) perform(uncertainAction.value) }
const prepareHandoff = async () => {
  if (loading.value || busy.value) return
  const taskId = props.taskId
  busy.value = '工程交接预览'; error.value = ''
  try {
    const result = await engineeringApi.handoff(taskId)
    if (!live || props.taskId !== taskId) return
    if (typeof result?.markdown !== 'string' || !result.markdown.trim()) throw new Error('服务未返回可用的工程交接正文。')
    clearHandoff(); handoff.value = result
    handoffUrl.value = URL.createObjectURL(new Blob([result.markdown], { type: 'text/markdown;charset=utf-8' }))
  } catch (failure) { if (live) error.value = () => (taskErrorText(failure)) }
  finally { if (live) busy.value = '' }
}
watch(() => props.taskVersion, () => read())
watch(() => props.taskId, () => {
  generation += 1; reading?.abort(); reading = null; snapshot.value = emptyState(); cursor.value = 0; events.value = []
  proposalId.value = ''; experimentId.value = ''; reworkReviewId.value = ''; findingResponses.value = {}; unknownReasons.value = {}; uncertainAction.value = null
  clearHandoff(); readFailed.value = true; read({ initial: true })
})
onMounted(() => { read({ initial: true }); timer = setInterval(() => { if (globalThis.document?.visibilityState !== 'hidden') read() }, 2000) })
onUnmounted(() => { live = false; generation += 1; clearInterval(timer); reading?.abort(); clearHandoff() })
</script>

<style scoped>
.engineering-workspace button { white-space: normal; overflow-wrap: anywhere; }
.engineering-workspace select { max-width: 100%; }
.engineering-workspace { min-width: 0; border: 1px solid var(--panel-border, #c2c4bc); background: var(--paper, #f8f8f4); color: var(--ink, #1e1e1e); animation: engineering-enter 220ms ease-out both; }
.engineering-workspace :where(p, label, details, summary, article) { min-width: 0; overflow-wrap: anywhere; }
.engineering-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 24px; padding: 28px 28px 22px; }
.engineering-eyebrow { margin: 0 0 12px; display: flex; gap: 20px; color: var(--ink-faint, #62645e); font: 14px/1.4 Consolas, 'Courier New', monospace; letter-spacing: .09em; }
.engineering-eyebrow span { letter-spacing: 0; }
.engineering-title { margin: 0; font-size: clamp(23px, 3vw, 31px); line-height: 1.12; font-weight: 650; letter-spacing: -.045em; }
.engineering-intro { margin-top: 12px; max-width: 700px; font-size: 15px; line-height: 1.75; color: var(--ink-soft, #595b56); }
.engineering-refresh { flex: 0 0 auto; display: inline-flex; gap: 16px; align-items: center; padding: 9px 12px; font-size: 14px; }
.engineering-refresh span { font-size: 17px; transition: transform 180ms ease; }
.engineering-refresh:hover span { transform: rotate(45deg); }
.engineering-workspace > p, .engineering-workspace > button, .engineering-workspace > details:not(.engineering-stage) { margin: 0 28px 12px; }
.engineering-workspace > p { font-size: 15px; line-height: 1.7; }
.engineering-result { padding: 12px 14px; border: 1px solid var(--panel-border, #c2c4bc); font: 14px/1.8 Consolas, monospace !important; }
.engineering-result.is-verified { border-left: 3px solid #35674c; background: #e8eee6; color: #28543d; }
.engineering-result.is-unverified { color: var(--ink-soft, #595b56); background: #eeefe9; }
.engineering-workspace > p[role='alert'] { padding: 12px 14px; border-left: 3px solid #9f3c34; background: #f4e9e5; color: #8d302a; }
.engineering-workspace > p[role='status'] { padding: 10px 14px; background: #eeefe9; color: var(--ink, #1e1e1e); }
.engineering-workspace > button:disabled { padding: 5px 8px; font: 13px Consolas, monospace; border: 1px dashed var(--panel-border, #c2c4bc); background: transparent; opacity: .7; }
.engineering-workspace > details:not(.engineering-stage) { padding: 11px 0; border-bottom: 1px solid var(--panel-border, #c2c4bc); }
.engineering-alert { padding: 15px; margin: 14px 28px; background: #f4eedc; border-left: 3px solid #987026; }
.engineering-alert p { margin-bottom: 12px; font-size: 15px; line-height: 1.7; }
.engineering-workspace > .engineering-pending { margin-top: 14px; padding: 12px 14px; border-left: 3px solid #987026; background: #f4eedc; color: #795719; }
.engineering-blockers { margin: 12px 28px; padding: 12px 14px 12px 28px; list-style: square; background: #f4eedc; }
.engineering-blockers li { line-height: 1.7; }
.engineering-stage { min-width: 0; border-top: 1px solid var(--panel-border, #c2c4bc); }
.engineering-stage-summary { position: relative; display: flex; align-items: center; gap: 20px; padding: 20px 56px 20px 28px; transition: background 140ms ease; }
.engineering-stage-summary:hover { background: #eeefe9; }
.engineering-stage-number { flex: 0 0 34px; color: var(--ink-faint, #62645e); font: 18px/1 Consolas, monospace; }
.engineering-stage-name { display: grid; gap: 5px; }
.engineering-stage-name > span { font: 12px/1.3 Consolas, monospace; letter-spacing: .08em; color: var(--ink-faint, #62645e); }
.engineering-stage-name strong { font-size: 15px; font-weight: 600; letter-spacing: -.015em; }
.engineering-stage-count { margin-left: auto; white-space: normal; text-align: right; overflow-wrap: anywhere; color: var(--ink-faint, #62645e); font: 13px/1.5 Consolas, monospace; }
.engineering-stage[open] > .engineering-stage-summary { background: #eeefe9; }
.engineering-stage[open] .engineering-stage-number { color: var(--ink, #1e1e1e); background: var(--accent, #c4e817); padding: 6px 3px; }
.engineering-stage-body { min-width: 0; display: grid; gap: 15px; padding: 8px 28px 28px; }
.engineering-stage-body > p, .engineering-authoring > p, .engineering-approval > p { font-size: 14px; line-height: 1.75; }
.engineering-stage-body > button { justify-self: start; }
.engineering-proposal-layout, .engineering-validation-layout { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 330px), 1fr)); gap: 26px; min-width: 0; }
.engineering-authoring, .engineering-approval, .engineering-test, .engineering-experiment { min-width: 0; display: flex; flex-direction: column; align-items: stretch; gap: 14px; }
.engineering-authoring > button, .engineering-test > button, .engineering-experiment > button { align-self: flex-start; }
.engineering-authoring > details { padding-top: 14px; border-top: 1px solid var(--panel-border, #c2c4bc); }
.engineering-stage-body label { color: var(--ink, #1e1e1e); font-size: 14px; line-height: 1.6; }
.engineering-field { width: 100%; min-width: 0; padding: 10px 11px; border: 1px solid var(--panel-border, #c2c4bc); border-radius: 0; background: #fff; color: var(--ink, #1e1e1e); font: 15px/1.6 'Segoe UI', Arial, sans-serif; transition: border-color 140ms ease, background 140ms ease; }
.engineering-field:hover:not(:disabled) { border-color: var(--ink-soft, #595b56); }
.engineering-field:focus { border-color: var(--ink, #1e1e1e); outline: 2px solid var(--accent, #c4e817); outline-offset: 1px; }
.engineering-field:disabled { opacity: .72; color: #777a73; background: #eeefe9; }
.engineering-workspace button { border-radius: 0; box-shadow: none; font-size: 14px; line-height: 1.5; }
.engineering-workspace .btn-tech:not(:disabled):hover { background: var(--ink, #1e1e1e); color: var(--paper, #f8f8f4); }
.engineering-workspace .btn-ignition:not(:disabled):hover { background: var(--accent, #c4e817); color: var(--ink, #1e1e1e); }
.engineering-approval-actions { display: flex; flex-wrap: wrap; gap: 9px; }
.engineering-approval-actions button { flex: 1 1 140px; padding: 11px; }
.engineering-record { min-width: 0; padding: 16px; border: 1px solid var(--panel-border, #c2c4bc); border-radius: 0; background: #fff; }
.engineering-record > p { font-size: 14px; line-height: 1.7; }
.engineering-record > p:first-child { font-weight: 600; color: var(--ink, #1e1e1e); }
.engineering-record > details { padding-top: 10px; }
.engineering-diff-review { padding: 0; background: #fff; border-color: var(--ink-soft, #595b56); }
.engineering-diff-review > p { padding: 12px 14px; margin: 0; border-bottom: 1px solid var(--panel-border, #c2c4bc); font: 13px/1.8 Consolas, monospace; }
.engineering-diff-review > .engineering-text { padding: 16px; margin: 0; min-height: 120px; max-height: 420px; }
.engineering-diff-review > details { padding: 12px 14px; border-top: 1px solid var(--panel-border, #c2c4bc); }
.engineering-text { min-width: 0; max-width: 100%; margin: 12px 0 0; padding: 13px; white-space: pre-wrap; overflow-wrap: anywhere; font: 14px/1.8 Consolas, 'Courier New', monospace; max-height: 26rem; overflow: auto; background: #f1f2ec; color: var(--ink-soft, #595b56); border: 1px solid var(--panel-border, #c2c4bc); }
.engineering-diff-review > .engineering-text { border: 0; background: #fff; color: var(--ink, #1e1e1e); }
.engineering-evidence-list { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr)); gap: 12px; }
.engineering-finding { border-left: 3px solid #987026; }
.engineering-finding-title { margin-top: 9px; font-size: 16px !important; font-weight: 500; }
.engineering-runs { min-width: 0; padding: 24px 28px; border-top: 1px solid var(--ink, #1e1e1e); }
.engineering-runs-heading { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding-bottom: 16px; }
.engineering-runs-heading .engineering-eyebrow { margin-bottom: 8px; }
.engineering-runs-heading h4 { font-size: 18px; font-weight: 600; letter-spacing: -.03em; }
.engineering-runs-heading > span { font: 23px Consolas, monospace; color: var(--ink-faint, #62645e); }
.engineering-job { border-top: 1px solid var(--panel-border, #c2c4bc); }
.engineering-job.is-unknown { border-left: 3px solid #987026; background: #f4eedc; }
.engineering-job-summary { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px 16px; padding: 15px 26px 15px 12px; }
.engineering-job-summary > span { font-size: 15px; }
.engineering-job-summary > strong { font: 13px/1.7 Consolas, monospace; color: var(--ink-soft, #595b56); }
.engineering-job-body { min-width: 0; padding: 0 14px 17px; display: grid; gap: 12px; }
.engineering-job-body > p { font: 13px/1.8 Consolas, monospace; }
.engineering-job-body label { display: block; margin-top: 10px; font-size: 14px; }
.engineering-job-body button { margin-top: 10px; padding: 10px 12px; }
.engineering-runs > p { padding: 16px 0; font-size: 14px; }
.engineering-runs > button { margin-top: 18px; padding: 10px 14px; }
.engineering-runs > details:not(.engineering-job) { margin-top: 20px; padding-top: 17px; border-top: 1px solid var(--panel-border, #c2c4bc); }
.engineering-workspace summary { position: relative; list-style: none; cursor: pointer; color: var(--ink, #1e1e1e); font-size: 14px; line-height: 1.6; }
.engineering-workspace summary::-webkit-details-marker { display: none; }
.engineering-workspace summary::after { content: '+'; position: absolute; right: 0; top: 0; font: 17px/1.4 Consolas, monospace; }
.engineering-workspace .engineering-stage-summary::after { right: 28px; top: 50%; transform: translateY(-50%); }
.engineering-workspace .engineering-job-summary::after { right: 8px; top: 13px; }
.engineering-workspace details[open] > summary::after { content: '−'; }
.engineering-workspace details[open] > :not(summary) { animation: engineering-enter 160ms ease-out; }
.engineering-workspace summary:focus-visible, .engineering-workspace button:focus-visible, .engineering-workspace a:focus-visible { outline: 2px solid var(--ink, #1e1e1e); outline-offset: 3px; }
.engineering-workspace a { color: var(--ink, #1e1e1e); text-underline-offset: 3px; }
.engineering-workspace a:hover { background: var(--accent, #c4e817); }
.engineering-workspace .text-amber-700 { color: #85601b; }
.engineering-workspace .text-red-600 { color: #9f3c34; }
@keyframes engineering-enter { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: translateY(0); } }
@media (max-width: 780px) { .engineering-heading { padding: 22px 18px 16px; gap: 14px; } .engineering-workspace > p, .engineering-workspace > button, .engineering-workspace > details:not(.engineering-stage) { margin-left: 18px; margin-right: 18px; } .engineering-stage-summary { gap: 12px; padding: 17px 42px 17px 18px; } .engineering-stage-count { font-size: 12px; } .engineering-stage-number { flex-basis: 28px; font-size: 16px; } .engineering-stage-name strong { font-size: 16px; } .engineering-stage-name > span { font-size: 11px; } .engineering-workspace .engineering-stage-summary::after { right: 18px; } .engineering-stage-body { padding: 8px 18px 22px; } .engineering-runs { padding: 22px 18px; } .engineering-alert, .engineering-blockers { margin-left: 18px; margin-right: 18px; } .engineering-job-summary { display: grid; } }
@media (prefers-reduced-motion: reduce) { .engineering-workspace, .engineering-workspace *, .engineering-workspace *::after { animation: none !important; transition: none !important; } }
</style>
