import taskApi, { createTaskApi } from './taskApi.js'

export function createStudioApi(options = {}) {
  const transport = options.transport || createTaskApi(options)
  const id = (value) => encodeURIComponent(value)
  const read = (path, reqOptions) => transport.request(`/studio${path}`, reqOptions)
  const send = (method, path, data, reqOptions) => transport.request(`/studio${path}`, {
    ...reqOptions,
    method,
    data,
  })
  return {
    bootstrap: (reqOptions) => read('/bootstrap', reqOptions),
    listQuests: (reqOptions) => read('/quests', reqOptions),
    updateProjectLifecycle: (projectId, data, reqOptions) => send('POST', `/projects/${id(projectId)}/lifecycle`, data, reqOptions),
    createQuest: (data, reqOptions) => send('POST', '/quests', data, reqOptions),
    quest: (questId, reqOptions) => read(`/quests/${id(questId)}`, reqOptions),
    updateQuest: (questId, data, reqOptions) => send('PATCH', `/quests/${id(questId)}`, data, reqOptions),
    freezeQuest: (questId, reqOptions) => send('POST', `/quests/${id(questId)}/freeze`, {}, reqOptions),
    guidancePacket: (questId, data, reqOptions) => send('POST', `/quests/${id(questId)}/guidance-packet`, data, reqOptions),
    importProposals: (questId, data, reqOptions) => send('POST', `/quests/${id(questId)}/import-proposals`, data, reqOptions),
    guide: (questId, data, reqOptions) => send('POST', `/quests/${id(questId)}/guide`, data, reqOptions),
    startAutoLoop: (questId, data, reqOptions) => send('POST', `/quests/${id(questId)}/auto-loop`, data, reqOptions),
    run: (runId, reqOptions) => read(`/runs/${id(runId)}`, reqOptions),
    cancelRun: (runId, reqOptions) => send('POST', `/runs/${id(runId)}/cancel`, {}, reqOptions),
    verifyCandidate: (questId, candidateId, reqOptions) => send('POST', `/quests/${id(questId)}/candidates/${id(candidateId)}/verify`, {}, reqOptions),
    runJevSentinel: (questId, candidateId, reqOptions) => send('POST', `/quests/${id(questId)}/candidates/${id(candidateId)}/jev-sentinel`, {}, reqOptions),
    rejectDefinition: (questId, candidateId, data, reqOptions) => send('POST', `/quests/${id(questId)}/candidates/${id(candidateId)}/reject-definition`, data, reqOptions),
    selectCandidate: (questId, candidateId, data, reqOptions) => send('POST', `/quests/${id(questId)}/candidates/${id(candidateId)}/select`, data, reqOptions),
    createManualCandidate: (questId, data, reqOptions) => send('POST', `/quests/${id(questId)}/candidates/manual`, data, reqOptions),
    forkCandidate: (questId, candidateId, data, reqOptions) => send('POST', `/quests/${id(questId)}/candidates/${id(candidateId)}/fork`, data, reqOptions),
    blueprint: (questId, reqOptions) => read(`/quests/${id(questId)}/blueprint`, reqOptions),
    factory: (questId, reqOptions) => read(`/quests/${id(questId)}/factory`, reqOptions),
    backfillFactoryReturns: (questId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/factory/backfill-returns`, data, reqOptions),
    recordFactoryStage: (questId, candidateId, data, reqOptions) => send('POST', `/quests/${id(questId)}/factory/pipeline/${id(candidateId)}/stage`, data, reqOptions),
    promoteFactoryCandidate: (questId, candidateId, data, reqOptions) => send('POST', `/quests/${id(questId)}/factory/pipeline/${id(candidateId)}/promote`, data, reqOptions),
    exportFactoryHandoff: (questId, candidateId, reqOptions) => read(`/quests/${id(questId)}/factory/pipeline/${id(candidateId)}/handoff`, reqOptions),
    compareFactoryCandidate: (questId, candidateId, baselineId = '', reqOptions) => read(
      `/quests/${id(questId)}/factory/compare/${id(candidateId)}${baselineId ? `?baseline_id=${id(baselineId)}` : ''}`,
      reqOptions,
    ),
    factoryBaselines: (reqOptions) => read('/factory/baselines', reqOptions),
    discoverM600Baselines: (reqOptions) => read('/factory/baselines/discover-m600', reqOptions),
    saveFactoryBaseline: (data, reqOptions) => send('POST', '/factory/baselines', data, reqOptions),
    importFactoryBaselineTrack: (baselineId, data, reqOptions) => send('POST', `/factory/baselines/${id(baselineId)}/import-track`, data, reqOptions),
    deleteFactoryBaseline: (baselineId, reqOptions) => send('DELETE', `/factory/baselines/${id(baselineId)}`, {}, reqOptions),
    shadowTracks: (questId, reqOptions) => read(`/quests/${id(questId)}/shadow`, reqOptions),
    lockShadow: (questId, data, reqOptions) => send('POST', `/quests/${id(questId)}/shadow/lock`, data, reqOptions),
    refreshShadow: (questId, trackId, reqOptions) => send('POST', `/quests/${id(questId)}/shadow/${id(trackId)}/refresh`, {}, reqOptions),
    syncShadowData: (questId, trackId, reqOptions) => send('POST', `/quests/${id(questId)}/shadow/${id(trackId)}/sync-data`, {}, reqOptions),
    liveModels: ({ refresh = false, allowNetwork = true } = {}, reqOptions) => read(
      `/models/live?refresh=${refresh ? 'true' : 'false'}&allow_network=${allowNetwork ? 'true' : 'false'}`,
      reqOptions,
    ),
    refreshModels: (reqOptions) => send('POST', '/models/refresh', {}, { timeoutMs: 30000, ...(reqOptions || {}) }),
    modelGovernance: (questId, reqOptions) => read(questId ? `/models/governance?quest_id=${encodeURIComponent(questId)}` : '/models/governance', reqOptions),
    lineage: (questId = '', scope = 'all', reqOptions) => {
      const qs = new URLSearchParams()
      if (questId) qs.set('quest_id', questId)
      if (scope) qs.set('scope', scope)
      return read(`/lineage?${qs.toString()}`, reqOptions)
    },
    updateModelLifecycle: (data, reqOptions) => send('POST', '/models/lifecycle', data, reqOptions),
    runModelCanary: (questId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/models/canary`, data, reqOptions),
    memories: (params = {}, reqOptions) => {
      const qs = new URLSearchParams()
      if (params.domain) qs.set('domain', params.domain)
      if (params.kind) qs.set('kind', params.kind)
      if (params.questId) qs.set('quest_id', params.questId)
      const suffix = qs.toString() ? `?${qs.toString()}` : ''
      return read(`/memories${suffix}`, reqOptions)
    },
    createMemory: (data, reqOptions) => send('POST', '/memories', data, reqOptions),
    importInverseMemories: (questId = '', reqOptions) => send(
      'POST',
      `/memories/import-inverse${questId ? `?quest_id=${id(questId)}` : ''}`,
      {},
      reqOptions,
    ),
    generateExam: (questId, data, reqOptions) => send('POST', `/quests/${id(questId)}/exams`, data, reqOptions),
    submitExamAnswer: (questId, examId, data, reqOptions) => send('POST', `/quests/${id(questId)}/exams/${id(examId)}/submit`, data, reqOptions),
    jevStatus: (reqOptions) => read('/jev/status', reqOptions),
    saveJevKey: (data, reqOptions) => send('POST', '/jev/key', data, reqOptions),
    evaluateJev: (data, reqOptions) => send('POST', '/jev/evaluate', data, reqOptions),
    deepseekTelemetry: (questId = '', reqOptions) => read(
      questId ? `/deepseek/telemetry?quest_id=${id(questId)}` : '/deepseek/telemetry',
      reqOptions,
    ),
    probeDeepseekCache: (data = {}, reqOptions) => send('POST', '/deepseek/probe-cache', data, reqOptions),
    exchangeLedger: (questId, reqOptions) => read(`/quests/${id(questId)}/exchange`, reqOptions),
    exportExchange: (questId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/exchange/export`, data, reqOptions),
    exportExchangeBundle: (questId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/exchange/export-bundle`, data, reqOptions),
    exportExchangeFile: (questId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/exchange/export-file`, data, reqOptions),
    previewExchangeImport: (questId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/exchange/preview-import`, data, reqOptions),
    previewExchangeUpload: (questId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/exchange/upload-preview`, data, reqOptions),
    parseConsensusFiles: (questId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/exchange/parse-consensus-files`, data, reqOptions),
    importExchange: (questId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/exchange/import`, data, reqOptions),
    importExchangeUpload: (questId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/exchange/upload-import`, data, reqOptions),
    auditExchangeMath: (questId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/exchange/math-audit`, data, reqOptions),
    checkExchangeReadiness: (questId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/exchange/readiness-check`, data, reqOptions),
    organizeExchangeTemp: (questId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/exchange/organize-temp`, data, reqOptions),
    aiReviewExchange: (questId, data = {}, reqOptions) => send(
      'POST',
      `/quests/${id(questId)}/exchange/ai-review`,
      data,
      { timeoutMs: 240000, ...(reqOptions || {}) },
    ),
    updateExchangeVerdict: (questId, checkpointId, data = {}, reqOptions) => send('POST', `/quests/${id(questId)}/exchange/${id(checkpointId)}/verdict`, data, reqOptions),
    diary: (questId, reqOptions) => read(`/quests/${id(questId)}/diary`, reqOptions),
    saveDiary: (questId, data, reqOptions) => send('PUT', `/quests/${id(questId)}/diary`, data, reqOptions),
    appendDiary: (questId, data, reqOptions) => send('POST', `/quests/${id(questId)}/diary/append`, data, reqOptions),
    listDebates: (questId, reqOptions) => read(`/quests/${id(questId)}/debates`, reqOptions),
    startDebate: (questId, data, reqOptions) => send('POST', `/quests/${id(questId)}/debates`, data, reqOptions),
    getDebate: (debateId, reqOptions) => read(`/debates/${id(debateId)}`, reqOptions),
    pauseDebate: (debateId, data = {}, reqOptions) => send('POST', `/debates/${id(debateId)}/pause`, data, reqOptions),
    resumeDebate: (debateId, data = {}, reqOptions) => send('POST', `/debates/${id(debateId)}/resume`, data, reqOptions),
    exportDebate: (debateId, data = {}, reqOptions) => send('POST', `/debates/${id(debateId)}/export`, data, { timeoutMs: 60000, ...(reqOptions || {}) }),
  }
}

export default createStudioApi({ transport: taskApi })
