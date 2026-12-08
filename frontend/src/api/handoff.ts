/** 虫情接办协同接口封装：关联回执、风险候选、复查更正、接办与台账。 */
import { request } from './client'

export type Candidate = {
  候选ID: number
  候选状态: string
  可办理: boolean
  建议动作: string
  排除原因: string
  回执编号: string
  回执状态: string
  回执ID: number
  古树编号: string
  古树名称: string
  防治记录ID: number
  防治编号: string
  害虫种类: string
  虫害部位: string
  部位键: string
  当前防治状态: string
  防治人: string
  最新复查更正: CorrectionSummary | null
  当前接办: AcceptanceSummary | null
  可重开接办: AcceptanceSummary | null
  receipt_id?: number
  pest_id?: number
  tree_code?: string
  location?: string
  candidate_state?: string
  actionable?: boolean
}

export type CorrectionSummary = {
  更正ID: number
  更正编号: string
  更正结论: string
  新现患证据: string
  有新现患证据: boolean
  巡护员: string
  更正日期: string
}

export type AcceptanceSummary = {
  接办ID: number
  接办编号: string
  状态: string
  风险员: string
  出工人: string
  终止原因: string
  重开次数: number
}

export type Receipt = {
  id: number
  回执编号: string
  状态: string
  核验状态: string
  来源编号: string
  目标评估编号: string
  古树编号: string
  古树名称: string
  害虫种类: string
  虫害部位: string
  部位键: string
  核验人: string
  签发时间: string
  取消原因: string
}

export type Correction = CorrectionSummary & {
  id: number
  状态: string
  防治记录ID: number
  防治编号: string
  古树编号: string
  虫害部位: string
  部位键: string
  送达时间: string
  备注: string
}

export type Acceptance = AcceptanceSummary & {
  id: number
  回执ID: number
  回执编号: string
  防治记录ID: number
  防治编号: string
  古树编号: string
  害虫种类: string
  虫害部位: string
  部位键: string
  接办范围: string
  范围来源: string
  出工时间: string
  终止时间: string
  重开次数: number
  原接办ID: number | null
  依据更正ID: number | null
  复核结论: string
  复核情况: string
  复核人: string
  复核日期: string
  完成时间: string
  下一轮检查日期: string
  下一轮检查状态: string
  创建时间: string
  更新时间: string
  事件台账?: WorkEvent[]
}

export type WorkEvent = {
  id: number
  时间: string
  类型: string
  角色: string
  操作人: string
  详情: string
  防治记录ID: number | null
  回执ID: number | null
  接办ID: number | null
  更正ID: number | null
  部位键: string
}

type Envelope = { ok: boolean; message: string }

async function postJson<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  const data = (await response.json()) as T & Envelope
  if (!response.ok || data.ok === false) {
    throw new Error(data.message || `接口 ${path} 调用失败`)
  }
  return data
}

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) throw new Error(`接口 ${path} 返回 ${response.status}`)
  return (await response.json()) as T
}

export function fetchCandidates(includeNonActionable = false): Promise<{ items: Candidate[]; total: number }> {
  const query = includeNonActionable ? '?include_non_actionable=true' : ''
  return getJson(`/api/risk-candidates${query}`)
}

export function fetchReceipts(pestId?: number): Promise<{ items: Receipt[]; total: number }> {
  const query = pestId ? `?pest_id=${pestId}` : ''
  return getJson(`/api/link-receipts${query}`)
}

export function fetchCorrections(pestId?: number): Promise<{ items: Correction[]; total: number }> {
  const query = pestId ? `?pest_id=${pestId}` : ''
  return getJson(`/api/pest-corrections${query}`)
}

export function fetchAcceptances(pestId?: number): Promise<{ items: Acceptance[]; total: number }> {
  const query = pestId ? `?pest_id=${pestId}` : ''
  return getJson(`/api/review-acceptances${query}`)
}

export function fetchAcceptanceDetail(id: number): Promise<{ acceptance: Acceptance }> {
  return getJson(`/api/review-acceptances/${id}`)
}

export function fetchEvents(pestId?: number): Promise<{ items: WorkEvent[]; total: number }> {
  const query = pestId ? `?pest_id=${pestId}` : ''
  return getJson(`/api/work-events${query}`)
}

export function acceptPest(body: Record<string, unknown>): Promise<Envelope & { acceptance: Acceptance; decision?: string }> {
  return postJson('/api/review-acceptances', body)
}

export function createCorrection(body: Record<string, unknown>): Promise<Envelope & { correction: Correction }> {
  return postJson('/api/pest-corrections', body)
}

export function dispatchAcceptance(id: number, worker: string, note = ''): Promise<Envelope & { acceptance: Acceptance }> {
  return postJson(`/api/review-acceptances/${id}/dispatch`, { worker, note })
}

export function reopenAcceptance(
  id: number,
  body: Record<string, unknown> = {},
): Promise<Envelope & { decision: string; acceptance: Acceptance; original?: Acceptance }> {
  return postJson(`/api/review-acceptances/${id}/reopen`, body)
}

export function completeAcceptance(id: number, body: Record<string, unknown>): Promise<Envelope & { acceptance: Acceptance }> {
  return postJson(`/api/review-acceptances/${id}/complete`, body)
}

export function cancelReceipt(id: number, reason: string, actor = '运营管理员'): Promise<Envelope> {
  return postJson(`/api/link-receipts/${id}/cancel`, { reason, actor })
}
