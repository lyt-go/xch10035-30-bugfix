<template>
  <section class="page">
    <header class="page-head">
      <div>
        <h2>运营概览</h2>
        <p class="page-desc">汇总各业务模块的关键指标和跨模块业务链路。</p>
      </div>
    </header>
    <p v-if="state === 'error'" role="alert">概览暂时无法读取。 <button class="btn" @click="reload">重试</button></p>
    <p v-else-if="state === 'loading'" role="status">正在读取概览…</p>
    <div v-if="state === 'ready'" class="stat-row">
      <article v-for="card in cards" :key="card.label" class="stat-card">
        <span class="stat-label">{{ card.label }}</span>
        <strong class="stat-value">{{ card.value }}</strong>
      </article>
    </div>
    <div v-if="state === 'ready'" class="table-scroll"><table class="data-table">
      <thead>
        <tr><th>业务模块</th><th>记录总数</th><th>待处理</th><th>异常量</th><th>跨模块链路</th></tr>
      </thead>
      <tbody>
        <tr v-for="row in moduleRows" :key="row.name">
          <td>{{ row.name }}</td>
          <td>{{ row.created }}</td>
          <td>{{ row.pending }}</td>
          <td>{{ row.abnormal }}</td>
          <td class="link-tags">
            <span v-for="link in (crossModuleMap[row.name] || [])" :key="link.name" class="link-tag">
              → {{ link.target_module }}
            </span>
            <span v-if="!crossModuleMap[row.name]?.length" class="no-link">—</span>
          </td>
        </tr>
      </tbody>
    </table></div>

    <!-- 跨模块链路详情 -->
    <div v-if="state === 'ready' && crossLinks.length" style="margin-top: 32px;">
      <h3 style="margin-bottom: 12px;">跨模块业务链路</h3>
      <div class="table-scroll"><table class="data-table">
        <thead>
          <tr><th>链路名称</th><th>源模块</th><th>触发状态</th><th>目标模块</th><th>源记录数</th><th>已关联数</th></tr>
        </thead>
        <tbody>
          <tr v-for="link in crossLinks" :key="link.name">
            <td>{{ link.name }}</td>
            <td>{{ link.source_module }}</td>
            <td>{{ link.trigger_status }}</td>
            <td>{{ link.target_module }}</td>
            <td>{{ link.source_count }}</td>
            <td :class="{ 'linked': link.linked_count > 0, 'unlinked': link.linked_count === 0 }">
              {{ link.linked_count }}
            </td>
          </tr>
        </tbody>
      </table></div>
    </div>

    <!-- 古树全景视图入口 -->
    <div v-if="state === 'ready'" style="margin-top: 32px;">
      <h3 style="margin-bottom: 12px;">古树跨模块全景查询</h3>
      <form style="display:flex; gap:8px; align-items:flex-end;" @submit.prevent="queryTreeView">
        <label>
          <span>古树编号</span>
          <input v-model="treeCodeQuery" placeholder="如 TREE-0001" style="width:200px;" />
        </label>
        <button class="btn primary" type="submit">查询</button>
      </form>
      <div v-if="treeView" class="tree-view" style="margin-top:16px; padding:16px; border:1px solid #e0e0e0; border-radius:8px;">
        <p><strong>古树：{{ treeView.tree_code }}</strong> | 涉及 {{ treeView.module_count }} 个模块，共 {{ treeView.total_entries }} 条记录</p>
        <div v-for="(count, mod) in treeView.modules" :key="mod" class="module-chip">{{ mod }}: {{ count }}条</div>
        <div v-if="treeView.cross_links.length">
          <p style="margin-top:12px;"><strong>关联链路（以有效关联回执为准）：</strong></p>
          <ul class="link-list">
            <li v-for="link in treeView.cross_links" :key="`${link.name}-${link.receipt_no ?? link.source_module}`">
              {{ link.name }}（{{ link.source_module }} → {{ link.target_module }}）
              <span v-if="link.receipt_no" class="receipt-tag" :class="link.receipt_status === '有效' ? 'receipt-valid' : 'receipt-cancelled'">
                {{ link.receipt_no }} · {{ link.receipt_status === '有效' ? '有效关联' : '已取消关联' }}<template v-if="link.location"> · {{ link.location }}</template>
              </span>
              <span v-else class="receipt-tag receipt-match">状态匹配</span>
            </li>
          </ul>
          <RouterLink class="handoff-link" to="/handoff">前往虫情接办协同处理 P2 →</RouterLink>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { fetchJson } from '@/api/client'

type Overview = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
type CrossLink = {
  name: string
  source_module: string
  target_module: string
  source_count: number
  linked_count: number
  trigger_status: string
}
type TreeCrossView = {
  tree_code: string
  module_count: number
  modules: Record<string, number>
  cross_links: {
    name: string
    source_module: string
    target_module: string
    type: string
    receipt_no?: string | null
    receipt_status?: string | null
    location?: string
    active?: boolean
  }[]
  total_entries: number
}

const cards = ref<Overview['cards']>([])
const moduleRows = ref<Overview['modules']>([])
const crossLinks = ref<CrossLink[]>([])
const crossModuleMap = ref<Record<string, { name: string; target_module: string }[]>>({})
const treeView = ref<TreeCrossView | null>(null)
const treeCodeQuery = ref('')

const state = ref<'loading' | 'ready' | 'error'>('loading')

const MODULE_NAME_MAP: Record<string, string> = {
  'tree_register': '古树登记', 'growth_monitor': '生长监测', 'soil_test': '土壤检测',
  'conserve_plan': '养护方案', 'pest_control': '病虫害防治', 'cavity_detect': '空洞探测',
  'pruning_record': '修剪记录', 'support_install': '支撑加固', 'root_protect': '根系保护',
  'trunk_measure': '树干测量', 'leaf_analysis': '叶片分析', 'irrigation_log': '灌溉记录',
  'heritage_sign': '铭牌管理', 'light_condition': '光照条件', 'risk_assess': '风险评估',
  'fertilizer_plan': '施肥方案', 'surround_env': '周边环境', 'propagation': '繁殖培育',
  'emergency_rescue': '应急救护', 'archive_report': '保护档案',
}

async function reload() {
  state.value = 'loading'
  try {
    const [overview, links] = await Promise.all([
      fetchJson<Overview>('/api/overview'),
      fetchJson<CrossLink[]>('/api/cross-links'),
    ])
    cards.value = overview.cards
    moduleRows.value = overview.modules
    crossLinks.value = links
    // 构建跨模块映射
    const linkMap: Record<string, { name: string; target_module: string }[]> = {}
    for (const link of links) {
      const srcName = MODULE_NAME_MAP[link.source_module] || link.source_module
      const tgtName = MODULE_NAME_MAP[link.target_module] || link.target_module
      if (!linkMap[srcName]) linkMap[srcName] = []
      linkMap[srcName].push({ name: link.name, target_module: tgtName })
    }
    crossModuleMap.value = linkMap
    state.value = 'ready'
  } catch {
    state.value = 'error'
  }
}

async function queryTreeView() {
  if (!treeCodeQuery.value.trim()) return
  try {
    treeView.value = await fetchJson<TreeCrossView>(`/api/tree-cross-view/${treeCodeQuery.value.trim()}`)
  } catch {
    treeView.value = null
  }
}

onMounted(reload)
</script>

<style scoped>
.link-tag {
  display: inline-block;
  background: #e8f5e9;
  color: #2e7d32;
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 12px;
  margin-right: 4px;
}
.no-link { color: #999; }
.linked { color: #2e7d32; font-weight: bold; }
.unlinked { color: #d32f2f; }
.module-chip {
  display: inline-block;
  background: #e3f2fd;
  color: #1565c0;
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 12px;
  margin: 2px;
}
.tree-view ul {
  padding-left: 20px;
}
.link-list li { margin-bottom: 6px; line-height: 1.6; }
.receipt-tag {
  display: inline-block;
  margin-left: 6px;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 12px;
}
.receipt-valid { background: #e3f4e8; color: #1d6b3c; }
.receipt-cancelled { background: #fdecea; color: #b42318; }
.receipt-match { background: #eef2f0; color: #50665e; }
.handoff-link { display: inline-block; margin-top: 8px; color: #175849; font-weight: 600; text-decoration: none; }
.handoff-link:hover { text-decoration: underline; }
</style>