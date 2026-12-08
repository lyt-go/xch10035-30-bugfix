<template>
  <section class="page handoff-page" data-testid="handoff-view">
    <header class="page-head">
      <div>
        <h2>虫情接办协同（P2 专项）</h2>
        <p class="page-desc">
          病虫害防治、风险评估候选与运营概览古树全景统一以<strong>有效关联回执</strong>为依据；
          接办、复查更正、出工与复核结果全程留痕，同一虫害部位最多一个可执行复核。
        </p>
      </div>
      <div class="page-actions">
        <label class="officer-pick">
          <span>当前风险员</span>
          <input v-model="officer" data-testid="officer-name" placeholder="如 韩评估" />
        </label>
        <button class="btn primary" data-testid="handoff-reload" type="button" :disabled="loading" @click="reloadAll">
          {{ loading ? '读取中…' : '刷新协同台账' }}
        </button>
      </div>
    </header>

    <p v-if="banner" :class="bannerOk ? 'banner ok' : 'banner err'" role="status" data-testid="handoff-banner">
      {{ banner }}
    </p>

    <div class="stat-row">
      <article class="stat-card"><span class="stat-label">有效关联回执</span><strong class="stat-value">{{ validReceiptCount }}</strong></article>
      <article class="stat-card"><span class="stat-label">可办理候选</span><strong class="stat-value">{{ candidates.length }}</strong></article>
      <article class="stat-card"><span class="stat-label">进行中复核</span><strong class="stat-value">{{ activeAcceptanceCount }}</strong></article>
      <article class="stat-card"><span class="stat-label">待重开/已终止接办</span><strong class="stat-value">{{ terminatedAcceptanceCount }}</strong></article>
      <article class="stat-card"><span class="stat-label">复查更正</span><strong class="stat-value">{{ corrections.length }}</strong></article>
    </div>

    <!-- 1. 风险候选 -->
    <h3 class="section-title">风险评估 · 可办理候选（来自有效回执）</h3>
    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>候选状态</th><th>回执</th><th>防治记录</th><th>古树</th><th>虫害部位</th>
            <th>防治状态</th><th>最新复查更正</th><th>当前接办</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="cand in candidates" :key="cand.回执ID" :data-testid="`candidate-${cand.防治记录ID}`" :data-state="cand.候选状态">
            <td><span class="badge" :class="badgeClass(cand.候选状态)">{{ cand.候选状态 }}</span></td>
            <td>{{ cand.回执编号 }}<br /><small>{{ cand.回执状态 }}</small></td>
            <td>{{ cand.防治编号 }}<br /><small>{{ cand.害虫种类 }} / {{ cand.防治人 }}</small></td>
            <td>{{ cand.古树编号 }}<br /><small>{{ cand.古树名称 }}</small></td>
            <td>{{ cand.虫害部位 }}</td>
            <td>{{ cand.当前防治状态 }}</td>
            <td>
              <template v-if="cand.最新复查更正">
                {{ cand.最新复查更正.更正编号 }} · {{ cand.最新复查更正.更正结论 }}
                <br /><small>{{ cand.最新复查更正.巡护员 }} / {{ cand.最新复查更正.更正日期 }}</small>
              </template>
              <span v-else class="muted">—</span>
            </td>
            <td>
              <template v-if="cand.当前接办">
                {{ cand.当前接办.接办编号 }}<br /><small>{{ cand.当前接办.状态 }} · {{ cand.当前接办.风险员 }}</small>
              </template>
              <span v-else class="muted">—</span>
            </td>
            <td class="row-actions">
              <button v-if="cand.建议动作 === 'accept'" class="link" type="button"
                      :data-testid="`accept-candidate-${cand.防治记录ID}`" @click="acceptCandidate(cand)">
                接办
              </button>
              <button v-else-if="cand.建议动作 === 'reopen_original' && cand.可重开接办" class="link" type="button"
                      :data-testid="`reopen-candidate-${cand.防治记录ID}`"
                      @click="reopen(cand.可重开接办!.接办ID)">
                重新打开原接办
              </button>
              <button v-if="cand.当前接办" class="link" type="button"
                      @click="openDetail(cand.当前接办.接办ID)">
                查看接办
              </button>
              <span v-if="cand.排除原因" class="exclude-reason">{{ cand.排除原因 }}</span>
            </td>
          </tr>
          <tr v-if="!candidates.length">
            <td colspan="9" class="empty-state">当前没有可办理候选：已控制且无新现患证据的记录不会作为未处置虫情展示</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 2. 复查更正登记 -->
    <h3 class="section-title">巡护员 · 复查更正登记（同部位新现患证据）</h3>
    <form class="filter-bar correction-form" data-testid="correction-form" @submit.prevent="submitCorrection">
      <label class="filter-item">
        <span>防治记录（P2 = PEST-0002）</span>
        <select v-model.number="correctionForm.pestId" data-testid="correction-pest">
          <option v-for="pest in pestOptions" :key="pest.id" :value="Number(pest.id)">
            {{ pest['防治编号'] }} · {{ pest['古树编号'] }} · {{ pest['虫害部位'] || '未登记部位' }}
          </option>
        </select>
      </label>
      <label class="filter-item">
        <span>虫害部位（与回执一致即同处）</span>
        <input v-model="correctionForm.location" data-testid="correction-location" placeholder="如 东南侧树冠·卵块集中枝" />
      </label>
      <label class="filter-item">
        <span>巡护员</span>
        <input v-model="correctionForm.reporter" data-testid="correction-reporter" />
      </label>
      <label class="filter-item">
        <span>更正结论</span>
        <select v-model="correctionForm.conclusion" data-testid="correction-conclusion">
          <option value="需要处理">需要处理（同处仍有现患）</option>
          <option value="无需处理">无需处理</option>
        </select>
      </label>
      <label class="filter-item grow">
        <span>新现患证据</span>
        <input v-model="correctionForm.evidence" data-testid="correction-evidence"
               placeholder="如 同部位卵块孵化、新幼虫排粪与叶片缺刻" />
      </label>
      <button class="btn primary" type="submit" :disabled="submitting">送达更正</button>
    </form>

    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr><th>更正编号</th><th>防治记录</th><th>部位</th><th>巡护员</th><th>结论</th><th>新现患证据</th><th>日期</th></tr>
        </thead>
        <tbody>
          <tr v-for="corr in corrections" :key="corr.id" :data-testid="`correction-${corr.id}`">
            <td>{{ corr.更正编号 }}</td>
            <td>{{ corr.防治编号 }}</td>
            <td>{{ corr.虫害部位 }}</td>
            <td>{{ corr.巡护员 }}</td>
            <td><span class="badge" :class="corr.更正结论 === '需要处理' ? 'badge-warn' : 'badge-ok'">{{ corr.更正结论 }}</span></td>
            <td class="evidence-cell">{{ corr.新现患证据 || '—' }}</td>
            <td>{{ corr.更正日期 }}</td>
          </tr>
          <tr v-if="!corrections.length"><td colspan="7" class="empty-state">暂无复查更正</td></tr>
        </tbody>
      </table>
    </div>

    <!-- 3. 接办记录 -->
    <h3 class="section-title">风险员 · 接办记录（断线可续办 / 可查终止原因）</h3>
    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>接办编号</th><th>状态</th><th>回执</th><th>防治记录/部位</th><th>风险员</th>
            <th>出工人</th><th>实际复核范围</th><th>终止原因 / 重开</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="acc in acceptances" :key="acc.id" :data-testid="`acceptance-${acc.id}`" :data-status="acc.状态">
            <td>{{ acc.接办编号 }}<br /><small v-if="acc.原接办ID">重开自 #{{ acc.原接办ID }}</small></td>
            <td><span class="badge" :class="acceptanceBadgeClass(acc.状态)">{{ acc.状态 }}</span></td>
            <td>{{ acc.回执编号 }}</td>
            <td>{{ acc.防治编号 }}<br /><small>{{ acc.虫害部位 }}</small></td>
            <td>{{ acc.风险员 }}</td>
            <td>{{ acc.出工人 || '—' }}<br v-if="acc.出工时间" /><small>{{ acc.出工时间 }}</small></td>
            <td class="scope-cell">{{ acc.接办范围 }}</td>
            <td class="reason-cell">
              <template v-if="acc.终止原因">{{ acc.终止原因 }}</template>
              <span v-else class="muted">—</span>
              <br /><small v-if="acc.重开次数">重开 {{ acc.重开次数 }} 次</small>
              <br v-if="acc.复核结论" /><small v-if="acc.复核结论">复核：{{ acc.复核结论 }}</small>
            </td>
            <td class="row-actions">
              <button class="link" type="button" @click="openDetail(acc.id)">详情/台账</button>
              <button v-if="acc.状态 === '已接办'" class="link" type="button"
                      :data-testid="`dispatch-${acc.id}`" @click="openDispatch(acc)">出工派工</button>
              <button v-if="executable(acc.状态)" class="link" type="button"
                      :data-testid="`complete-${acc.id}`" @click="openComplete(acc)">提交复核结果</button>
              <button v-if="acc.状态 === '已终止'" class="link" type="button"
                      :data-testid="`reopen-${acc.id}`" @click="reopen(acc.id)">重新打开核对</button>
            </td>
          </tr>
          <tr v-if="!acceptances.length"><td colspan="9" class="empty-state">暂无接办记录；在上方候选中点击「接办」即凭有效回执建单</td></tr>
        </tbody>
      </table>
    </div>

    <!-- 4. 关联回执 -->
    <h3 class="section-title">关联回执（三个入口的共同依据，旧关联可追溯）</h3>
    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr><th>回执编号</th><th>状态</th><th>防治记录</th><th>古树</th><th>虫害部位</th><th>核验</th><th>取消原因</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="rcpt in receipts" :key="rcpt.id" :data-testid="`receipt-${rcpt.id}`">
            <td>{{ rcpt.回执编号 }}</td>
            <td><span class="badge" :class="rcpt.状态 === '有效' ? 'badge-ok' : 'badge-off'">{{ rcpt.状态 }}</span></td>
            <td>{{ rcpt.来源编号 }}</td>
            <td>{{ rcpt.古树编号 }} {{ rcpt.古树名称 }}</td>
            <td>{{ rcpt.虫害部位 }}</td>
            <td>{{ rcpt.核验状态 }}<br /><small>{{ rcpt.核验人 }}</small></td>
            <td class="reason-cell">{{ rcpt.取消原因 || '—' }}</td>
            <td class="row-actions">
              <button v-if="rcpt.状态 === '有效'" class="link danger" type="button"
                      :data-testid="`cancel-receipt-${rcpt.id}`" @click="cancelReceipt(rcpt)">取消关联</button>
              <span v-else class="muted">已取消留痕</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 5. 事件台账 -->
    <h3 class="section-title">出工与处置台账（历史上谁已出工可查清）</h3>
    <form class="filter-bar" @submit.prevent="loadEvents">
      <label class="filter-item">
        <span>台账范围</span>
        <select v-model.number="eventPestFilter" data-testid="event-pest-filter">
          <option :value="0">全部协同事件</option>
          <option :value="2">仅 P2 / PEST-0002</option>
          <option :value="1">仅 PEST-0001</option>
          <option :value="3">仅 PEST-0003</option>
        </select>
      </label>
      <button class="btn" type="submit">筛选台账</button>
    </form>
    <div class="table-scroll">
      <table class="data-table">
        <thead><tr><th>时间</th><th>类型</th><th>角色</th><th>操作人</th><th>详情</th></tr></thead>
        <tbody>
          <tr v-for="evt in events" :key="evt.id" :data-testid="`event-${evt.id}`">
            <td class="nowrap">{{ evt.时间 }}</td>
            <td>{{ evt.类型 }}</td>
            <td>{{ evt.角色 }}</td>
            <td>{{ evt.操作人 }}</td>
            <td class="scope-cell">{{ evt.详情 }}</td>
          </tr>
          <tr v-if="!events.length"><td colspan="5" class="empty-state">暂无台账事件</td></tr>
        </tbody>
      </table>
    </div>

    <!-- 出工弹窗 -->
    <div v-if="dispatchTarget" class="modal-backdrop" data-testid="dispatch-modal" @click.self="dispatchTarget = null">
      <form class="modal" @submit.prevent="submitDispatch">
        <h3>出工派工 · {{ dispatchTarget.接办编号 }}</h3>
        <p class="page-desc">同一部位的可执行复核唯一；出工事实将记入台账，重开核对时据此判断「沿用原出工」。</p>
        <label class="create-field"><span>出工人</span><input v-model="dispatchWorker" data-testid="dispatch-worker" required /></label>
        <label class="create-field"><span>派工说明</span><input v-model="dispatchNote" data-testid="dispatch-note" /></label>
        <div class="page-actions">
          <button class="btn" type="button" @click="dispatchTarget = null">取消</button>
          <button class="btn primary" type="submit" :disabled="submitting">确认出工</button>
        </div>
      </form>
    </div>

    <!-- 复核结果弹窗 -->
    <div v-if="completeTarget" class="modal-backdrop" data-testid="complete-modal" @click.self="completeTarget = null">
      <form class="modal" @submit.prevent="submitComplete">
        <h3>提交复核结果 · {{ completeTarget.接办编号 }}</h3>
        <p class="page-desc">结果将回写病虫害防治记录，供原防治班查看并办理下一轮检查。</p>
        <label class="create-field"><span>复核结论</span><input v-model="completeForm.conclusion" data-testid="complete-conclusion" required /></label>
        <label class="create-field"><span>复核情况</span><textarea v-model="completeForm.findings" rows="3" data-testid="complete-findings"></textarea></label>
        <label class="create-field"><span>复核人</span><input v-model="completeForm.reviewer" data-testid="complete-reviewer" /></label>
        <label class="create-field"><span>下一轮检查日期</span><input v-model="completeForm.nextCheckDate" type="date" data-testid="complete-next-date" /></label>
        <div class="page-actions">
          <button class="btn" type="button" @click="completeTarget = null">取消</button>
          <button class="btn primary" type="submit" :disabled="submitting">提交并回写防治记录</button>
        </div>
      </form>
    </div>

    <!-- 接办详情/台账弹窗 -->
    <div v-if="detail" class="modal-backdrop" data-testid="detail-modal" @click.self="detail = null">
      <div class="modal">
        <h3>{{ detail.接办编号 }} · {{ detail.状态 }}</h3>
        <dl class="detail-dl">
          <dt>依据回执</dt><dd>{{ detail.回执编号 }}（{{ detail.回执ID }}）</dd>
          <dt>防治记录</dt><dd>{{ detail.防治编号 }} · {{ detail.古树编号 }} · {{ detail.虫害部位 }}</dd>
          <dt>风险员 / 出工人</dt><dd>{{ detail.风险员 }} / {{ detail.出工人 || '未出工' }}</dd>
          <dt>实际复核范围</dt><dd>{{ detail.接办范围 }}</dd>
          <dt>终止原因</dt><dd class="reason-cell">{{ detail.终止原因 || '—' }}</dd>
          <dt>复核结果</dt><dd>{{ detail.复核结论 || '—' }} {{ detail.复核情况 }}</dd>
          <dt>下一轮检查</dt><dd>{{ detail.下一轮检查日期 || '未排期' }} {{ detail.下一轮检查状态 }}</dd>
        </dl>
        <h4>事件台账</h4>
        <ul class="event-list">
          <li v-for="evt in detail.事件台账 || []" :key="evt.id">
            <strong>{{ evt.时间 }} · {{ evt.类型 }}</strong>（{{ evt.角色 }} {{ evt.操作人 }}）
            <div>{{ evt.详情 }}</div>
          </li>
          <li v-if="!(detail.事件台账 && detail.事件台账.length)" class="muted">暂无事件</li>
        </ul>
        <div class="page-actions">
          <button class="btn primary" type="button" @click="detail = null">关闭</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { listEntries } from '@/api/backend-service'
import {
  acceptPest,
  cancelReceipt as cancelReceiptApi,
  completeAcceptance,
  createCorrection,
  dispatchAcceptance,
  fetchAcceptanceDetail,
  fetchAcceptances,
  fetchCandidates,
  fetchCorrections,
  fetchEvents,
  fetchReceipts,
  reopenAcceptance,
  type Acceptance,
  type Candidate,
  type Correction,
  type Receipt,
  type WorkEvent,
} from '@/api/handoff'
import type { EntryRow } from '@/data/types'

const officer = ref('韩评估')
const loading = ref(false)
const submitting = ref(false)
const banner = ref('')
const bannerOk = ref(true)

const candidates = ref<Candidate[]>([])
const receipts = ref<Receipt[]>([])
const corrections = ref<Correction[]>([])
const acceptances = ref<Acceptance[]>([])
const events = ref<WorkEvent[]>([])
const pestOptions = ref<EntryRow[]>([])
const eventPestFilter = ref(2)

const correctionForm = ref({
  pestId: 2,
  location: '东南侧树冠·卵块集中枝',
  reporter: '李巡护',
  conclusion: '需要处理',
  evidence: '',
})

const dispatchTarget = ref<Acceptance | null>(null)
const dispatchWorker = ref('韩评估')
const dispatchNote = ref('')

const completeTarget = ref<Acceptance | null>(null)
const completeForm = ref({ conclusion: '', findings: '', reviewer: '韩评估', nextCheckDate: '' })

const detail = ref<Acceptance | null>(null)

const validReceiptCount = computed(() => receipts.value.filter((r) => r.状态 === '有效').length)
const activeAcceptanceCount = computed(() => acceptances.value.filter((a) => executable(a.状态)).length)
const terminatedAcceptanceCount = computed(() => acceptances.value.filter((a) => a.状态 === '已终止').length)

function executable(status: string): boolean {
  return status === '已接办' || status === '已出工' || status === '复核中'
}

function badgeClass(state: string): string {
  if (state === '可办理') return 'badge-ok'
  if (state === '复查更正待重开') return 'badge-warn'
  if (state === '已控制无新现患') return 'badge-off'
  if (executable(state)) return 'badge-info'
  return 'badge-off'
}

function acceptanceBadgeClass(status: string): string {
  if (status === '已完成') return 'badge-ok'
  if (status === '已终止') return 'badge-off'
  if (executable(status)) return 'badge-info'
  return 'badge-warn'
}

function notify(message: string, ok = true) {
  banner.value = message
  bannerOk.value = ok
}

async function reloadAll() {
  loading.value = true
  banner.value = ''
  try {
    const [cand, rcpt, corr, acc, evt] = await Promise.all([
      fetchCandidates(false),
      fetchReceipts(),
      fetchCorrections(),
      fetchAcceptances(),
      fetchEvents(),
    ])
    candidates.value = cand.items
    receipts.value = rcpt.items
    corrections.value = corr.items
    acceptances.value = acc.items
    events.value = evt.items
  } catch (error) {
    notify(error instanceof Error ? error.message : '协同数据读取失败', false)
  } finally {
    loading.value = false
  }
}

async function loadEvents() {
  try {
    const data = await fetchEvents(eventPestFilter.value === 0 ? undefined : eventPestFilter.value)
    events.value = data.items
  } catch (error) {
    notify(error instanceof Error ? error.message : '台账读取失败', false)
  }
}

async function loadPestOptions() {
  try {
    const page = await listEntries('pest_control', {})
    pestOptions.value = page.items
    const p2 = page.items.find((row) => Number(row.id) === 2)
    if (p2 && !correctionForm.value.location) {
      correctionForm.value.location = String(p2['虫害部位'] ?? '')
    }
  } catch {
    // 选项加载失败不阻断主流程
  }
}

async function acceptCandidate(cand: Candidate) {
  try {
    const result = await acceptPest({ receipt_id: cand.回执ID, officer: officer.value })
    notify(result.message || '接办已创建')
    await reloadAll()
  } catch (error) {
    notify(error instanceof Error ? error.message : '接办失败', false)
  }
}

async function submitCorrection() {
  submitting.value = true
  try {
    const result = await createCorrection({
      pest_id: correctionForm.value.pestId,
      location: correctionForm.value.location,
      reporter: correctionForm.value.reporter,
      conclusion: correctionForm.value.conclusion,
      evidence: correctionForm.value.evidence,
    })
    notify(result.message)
    correctionForm.value.evidence = ''
    await reloadAll()
  } catch (error) {
    notify(error instanceof Error ? error.message : '更正登记失败', false)
  } finally {
    submitting.value = false
  }
}

function openDispatch(acc: Acceptance) {
  dispatchTarget.value = acc
  dispatchWorker.value = acc.风险员 || officer.value
  dispatchNote.value = ''
}

async function submitDispatch() {
  if (!dispatchTarget.value) return
  submitting.value = true
  try {
    const result = await dispatchAcceptance(dispatchTarget.value.id, dispatchWorker.value, dispatchNote.value)
    notify(result.message)
    dispatchTarget.value = null
    await reloadAll()
  } catch (error) {
    notify(error instanceof Error ? error.message : '出工登记失败', false)
  } finally {
    submitting.value = false
  }
}

function openComplete(acc: Acceptance) {
  completeTarget.value = acc
  completeForm.value = {
    conclusion: '',
    findings: '',
    reviewer: acc.出工人 || acc.风险员 || officer.value,
    nextCheckDate: '',
  }
}

async function submitComplete() {
  if (!completeTarget.value) return
  submitting.value = true
  try {
    const result = await completeAcceptance(completeTarget.value.id, { ...completeForm.value })
    notify(result.message)
    completeTarget.value = null
    await reloadAll()
  } catch (error) {
    notify(error instanceof Error ? error.message : '复核结果提交失败', false)
  } finally {
    submitting.value = false
  }
}

async function reopen(id: number) {
  try {
    const result = await reopenAcceptance(id, { actor: officer.value })
    const decisionText: Record<string, string> = {
      continue_original: '已沿用原出工继续同一复核',
      reaccept: '已核对为重新受理，新接办已建立',
      already_reaccepted: '原接办此前已重新受理，直接继续子接办',
      active: '原接办仍可执行，可直接接着办',
    }
    notify(`${result.message}（核对结论：${decisionText[result.decision] || result.decision}）`)
    await reloadAll()
    if (detail.value && detail.value.id === id) await openDetail(id)
  } catch (error) {
    notify(error instanceof Error ? error.message : '重开失败', false)
  }
}

async function cancelReceipt(rcpt: Receipt) {
  const reason = window.prompt(`取消回执 ${rcpt.回执编号} 的关联原因：`, '关联核验有误，取消关联')
  if (reason === null) return
  try {
    const result = await cancelReceiptApi(rcpt.id, reason || '人工取消', officer.value)
    notify(result.message)
    await reloadAll()
  } catch (error) {
    notify(error instanceof Error ? error.message : '取消关联失败', false)
  }
}

async function openDetail(id: number) {
  try {
    const data = await fetchAcceptanceDetail(id)
    detail.value = data.acceptance
  } catch (error) {
    notify(error instanceof Error ? error.message : '接办详情读取失败', false)
  }
}

onMounted(() => {
  void reloadAll()
  void loadPestOptions()
})
</script>

<style scoped>
.section-title { margin: 26px 0 10px; font-size: 17px; color: #193e33; }
.officer-pick { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.officer-pick input { border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; min-width: 140px; }
.banner { padding: 10px 14px; border-radius: 8px; margin: 10px 0; font-size: 13px; }
.banner.ok { background: #e7f4ec; color: #1d6b3c; border: 1px solid #bfe3cd; }
.banner.err { background: #fdecea; color: #b42318; border: 1px solid #f5c6c2; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; white-space: nowrap; }
.badge-ok { background: #e3f4e8; color: #1d6b3c; }
.badge-warn { background: #fff3e0; color: #9a5b06; }
.badge-info { background: #e6efff; color: #1f4fb0; }
.badge-off { background: #eceff1; color: #52606d; }
.muted { color: var(--muted); }
.nowrap { white-space: nowrap; }
.grow { flex: 1 1 220px; }
.correction-form .filter-item select,
.correction-form .filter-item input { width: 100%; min-width: 160px; }
.scope-cell { min-width: 220px; max-width: 360px; white-space: normal; line-height: 1.5; }
.reason-cell { min-width: 180px; max-width: 300px; white-space: normal; line-height: 1.5; color: #7a4a12; }
.evidence-cell { min-width: 200px; max-width: 320px; white-space: normal; line-height: 1.5; }
.exclude-reason { display: block; margin-top: 6px; color: #b42318; font-size: 12px; max-width: 220px; }
.link.danger { color: #b42318; }
.detail-dl { display: grid; grid-template-columns: 130px 1fr; gap: 6px 12px; font-size: 13px; margin: 12px 0; }
.detail-dl dt { color: var(--muted); }
.detail-dl dd { margin: 0; line-height: 1.6; }
.event-list { list-style: none; padding: 0; margin: 8px 0; max-height: 260px; overflow-y: auto; }
.event-list li { border-bottom: 1px solid #eef2ef; padding: 8px 0; font-size: 13px; line-height: 1.5; }
.event-list li div { color: #44544c; }
textarea { width: 100%; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; resize: vertical; }
h4 { margin: 14px 0 6px; }
</style>
