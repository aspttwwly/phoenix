import assert from 'node:assert/strict'
import test from 'node:test'
import { patchErrorMessage, patchReviewPresentation, patchReviewState } from '../src/patchReviewState.js'

const qualified = {
  ok: true,
  transport_ok: true,
  report_valid: true,
  subject_match: true,
  evidence_valid: true,
  verdict: 'APPROVE',
}

test('a successful legacy call with an APPROVE string is still unverified', () => {
  const state = patchReviewState({ ok: true, verdict: 'APPROVE', output: 'Tests passed.' })
  assert.equal(state.transportOk, true)
  assert.equal(state.callLabel, '模型调用成功')
  assert.equal(state.verdict, 'UNVERIFIED')
})

test('every review qualification must be explicitly true before showing approval', () => {
  for (const field of ['transport_ok', 'report_valid', 'subject_match', 'evidence_valid']) {
    for (const value of [false, undefined, null, 'true', 1]) {
      assert.equal(patchReviewState({ ...qualified, [field]: value }).verdict, 'UNVERIFIED', `${field}=${value}`)
    }
  }
  assert.equal(patchReviewState(qualified).verdict, 'APPROVE')
})

test('a failed call cannot receive approval even if other fields claim success', () => {
  const state = patchReviewState({ ...qualified, ok: false })
  assert.equal(state.transportOk, false)
  assert.equal(state.verdict, 'UNVERIFIED')
})

test('call success does not collapse substantive issues or a required decision into approval', () => {
  assert.equal(patchReviewState({ ...qualified, verdict: 'ISSUES' }).verdict, 'ISSUES')
  assert.equal(patchReviewState({ ...qualified, verdict: 'NEEDS_DECISION' }).verdict, 'NEEDS_DECISION')
})

test('unknown, missing and malformed responses remain unverified', () => {
  for (const result of [null, undefined, {}, 'APPROVE', { ...qualified, verdict: 'SUCCESS' }]) {
    assert.equal(patchReviewState(result).verdict, 'UNVERIFIED')
  }
})

test('an approval summary requires nonempty, individually qualified approving reports', () => {
  for (const reviews of [[], null, [{ ...qualified, verdict: 'ISSUES' }], [{ ok: true, verdict: 'APPROVE' }]]) {
    assert.equal(patchReviewPresentation({ ...qualified, reviews }).summary.verdict, 'UNVERIFIED')
  }
  assert.equal(patchReviewPresentation({ ...qualified, reviews: [qualified] }).summary.verdict, 'APPROVE')
})

test('an unverified aggregate stays unverified even when an individual report approves', () => {
  const result = patchReviewPresentation({ ...qualified, verdict: 'UNVERIFIED', reviews: [qualified] })
  assert.equal(result.summary.verdict, 'UNVERIFIED')
  assert.equal(result.reviews[0].verdict, 'APPROVE')
})

test('HTTP 501 structured details produce readable errors', () => {
  assert.equal(patchErrorMessage({ response: { data: { detail: {
    code: 'not_implemented', message: '网页暂未接通验证流程。',
  } } } }), '网页暂未接通验证流程。')
  assert.match(patchErrorMessage({ response: { data: { detail: { code: 'not_implemented' } } } }), /暂未接通/)
  assert.equal(patchErrorMessage({ response: { data: { detail: [{ msg: 'Missing diff' }] } } }), 'Missing diff')
  assert.equal(patchErrorMessage({ message: 'Network Error' }), 'Network Error')
})
