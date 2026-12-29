import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createChatState, processV2Record } from '../v2StreamParser'

// Contract test: the live streaming parser must project the same `records` into
// the same canonical block list as the backend `topic_task_store._project_sdk_records`.
// The Python side locks the same fixtures in test_sdk_block_projection_contract.py.
// vitest runs from the dataagent-frontend root, so `..` reaches the dataagent dir.
const casesPath = resolve(process.cwd(), '..', 'contracts', 'sdk-block-projection', 'cases.json')
const fixtures = JSON.parse(readFileSync(casesPath, 'utf-8'))

// Normalize v2StreamParser blocks to the shared canonical shape.
function toCanonical(blocks) {
  const canonical = []
  for (const block of blocks) {
    if (block.type === 'tool_use') {
      canonical.push({
        kind: 'tool_use',
        tool_name: block.name ?? null,
        ...('tool_title' in block ? { tool_title: block.tool_title } : {}),
        input: block.input ?? null,
        output: block.output ?? null,
        is_error: Boolean(block.is_error),
        ...(block.awaiting_approval ? { awaiting_approval: true } : {}),
        ...(block.approval_status ? { approval_status: block.approval_status } : {}),
      })
    } else if (block.type === 'permission_request') {
      canonical.push({
        kind: 'permission_request',
        tool_name: block.tool_name ?? null,
        ...('tool_title' in block ? { tool_title: block.tool_title } : {}),
        ...(block.tool_call_id ? { tool_call_id: block.tool_call_id } : {}),
        ...('destructive' in block ? { destructive: Boolean(block.destructive) } : {}),
        risk_level: block.risk_level ?? null,
        title: block.title ?? null,
        summary: block.summary ?? null,
        decision: block.decision ?? null,
        ...(block.child_task_id ? { child_task_id: block.child_task_id } : {}),
        ...(block.child_topic_id ? { child_topic_id: block.child_topic_id } : {}),
        ...(block.agent_id ? { agent_id: block.agent_id } : {}),
        ...(block.agent_name ? { agent_name: block.agent_name } : {}),
      })
    } else if (block.type === 'question_request') {
      canonical.push({
        kind: 'question_request',
        request_id: block.requestId ?? null,
        questions: block.questions ?? [],
        answered: Boolean(block.answered),
        answers: block.answers ?? [],
        ...(block.child_task_id ? { child_task_id: block.child_task_id } : {}),
        ...(block.child_topic_id ? { child_topic_id: block.child_topic_id } : {}),
        ...(block.agent_id ? { agent_id: block.agent_id } : {}),
        ...(block.agent_name ? { agent_name: block.agent_name } : {}),
      })
    } else if (block.type === 'delegation') {
      canonical.push({
        kind: 'delegation',
        delegation_no: Number(block.delegation_no || 0),
        agent_id: block.agent_id || '',
        agent_name: block.agent_name || '',
        child_topic_id: block.child_topic_id || '',
        child_task_id: block.child_task_id || '',
        status: block.status || 'running',
        ...(block.task ? { task: block.task } : {}),
        ...('truncated' in block ? { truncated: Boolean(block.truncated) } : {}),
      })
    } else {
      const text = String(block.content ?? '')
      if (!text.trim()) continue
      canonical.push({ kind: block.type, text })
    }
  }
  return canonical
}

describe('v2StreamParser projection contract', () => {
  it('loads shared golden fixtures', () => {
    expect(Array.isArray(fixtures.cases) && fixtures.cases.length).toBeTruthy()
  })

  for (const testCase of fixtures.cases) {
    it(`matches golden fixture: ${testCase.name}`, () => {
      const state = createChatState()
      for (const record of testCase.records) processV2Record(state, record)
      expect(toCanonical(state.blocks)).toEqual(testCase.expected)
    })
  }
})
