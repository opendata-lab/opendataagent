<template>
  <fieldset class="mcp-tools" :aria-label="serverName + ' 工具'" :disabled="disabled">
    <div class="mode">
      <select :value="isAllMode ? 'all' : 'selected'" :aria-label="serverName + ' 工具范围'"
              :disabled="loading || !!error" @change="changeMode">
        <option value="all">全部（含未来新增）</option>
        <option value="selected">仅选中</option>
      </select>
      <span v-if="loading" role="status">正在获取工具…</span>
      <span v-else-if="!error" class="summary">
        <span>{{ isAllMode ? `全部 ${tools.length} 个工具` : `已选 ${selectedCount} / ${tools.length}` }}</span>
        <button v-if="hasList" type="button" class="toggle-btn" :aria-expanded="expanded"
                @click="expanded = !expanded">{{ expanded ? "收起" : "展开" }}</button>
      </span>
    </div>
    <div v-if="error" role="alert" class="error-row">
      {{ error }}
      <button type="button" @click="detect">重试</button>
    </div>
    <template v-else-if="!loading">
      <div v-if="!tools.length" class="empty-hint">未发现工具</div>
      <div v-if="expanded && hasList" class="picker-body">
        <div v-if="tools.length > 8" class="search-row">
          <input v-model="query" type="search" class="tool-search"
                 :aria-label="serverName + ' 搜索工具'" placeholder="搜索工具名、标题或描述…" />
          <span v-if="trimmedQuery" class="match-count">{{ filteredTools.length }}/{{ tools.length }}</span>
        </div>
        <div v-if="!isAllMode && tools.length" class="bulk-actions">
          <button type="button" :disabled="!filteredTools.length" @click="applyBulk('all')">全选</button>
          <button type="button" :disabled="!filteredTools.length" @click="applyBulk('none')">清空</button>
          <button type="button" :disabled="!filteredTools.length" @click="applyBulk('read')">只选只读</button>
        </div>
        <div class="tool-list">
          <div v-if="tools.length && !filteredTools.length" class="empty-hint">无匹配工具</div>
          <section v-for="group in groupedTools" :key="group.key" class="tool-group">
            <button type="button" class="group-header" :aria-expanded="!collapsedGroups[group.key]"
                    @click="collapsedGroups[group.key] = !collapsedGroups[group.key]">
              <span class="group-title">
                <span class="chevron" aria-hidden="true">{{ collapsedGroups[group.key] ? "▸" : "▾" }}</span>
                <span class="group-label" :class="group.key">{{ group.label }}</span>
              </span>
              <span class="group-count">
                {{ isAllMode ? `${group.tools.length}` : `${group.selectedCount}/${group.tools.length}` }}
              </span>
            </button>
            <div v-if="!collapsedGroups[group.key]" class="group-items">
              <div v-for="tool in group.tools" :key="tool.name" class="tool" :class="{ readonly: isAllMode }">
                <input v-if="!isAllMode" :id="toolId(tool.name)" type="checkbox"
                       :checked="selected.has(tool.name)" @change="toggle(tool.name, $event.target.checked)" />
                <div class="tool-body">
                  <component :is="isAllMode ? 'div' : 'label'" :for="isAllMode ? undefined : toolId(tool.name)" class="tool-head">
                    <strong>{{ tool.title || tool.name }}</strong>
                    <code v-if="tool.title && tool.title !== tool.name">{{ tool.name }}</code>
                  </component>
                  <span v-if="tool.description" class="description" :class="{ expanded: expandedDescs.has(tool.name) }"
                        :title="tool.description" role="button" tabindex="0" :aria-expanded="expandedDescs.has(tool.name)"
                        @click="toggleDescription(tool.name)" @keydown.enter.prevent="toggleDescription(tool.name)"
                        @keydown.space.prevent="toggleDescription(tool.name)">{{ tool.description }}</span>
                </div>
                <span class="risk" :class="group.key">{{ group.label }}</span>
              </div>
            </div>
          </section>
          <section v-if="missing.length" class="tool-group missing-group">
            <div class="group-header static">
              <span class="group-title">未发现的已选工具</span>
              <span class="group-count">{{ missing.length }}</span>
            </div>
            <label v-for="name in missing" :key="name" class="tool missing">
              <input type="checkbox" checked @change="toggle(name, false)" />
              <span class="tool-body"><code>{{ name }}</code></span>
              <span class="missing-tag">未发现</span>
            </label>
          </section>
        </div>
      </div>
    </template>
  </fieldset>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from "vue";
import { dataagentApi } from "@/api/dataagent";

const props = defineProps({
  serverId: { type: String, required: true },
  serverName: { type: String, required: true },
  selection: Array,
  disabled: Boolean,
});
const emit = defineEmits(["change"]);

const toolId = (name) => `mcp-tool-${encodeURIComponent(props.serverId)}-${encodeURIComponent(name)}`;

const loading = ref(true);
const error = ref("");
const tools = ref([]);
const query = ref("");
const isAllMode = computed(() => props.selection === undefined);
const expanded = ref(!isAllMode.value);
const collapsedGroups = reactive({ destructive: false, read: false, write: false });
const expandedDescs = ref(new Set());

watch(isAllMode, (all) => {
  expanded.value = !all;
  if (all) query.value = "";
});

const names = computed(() => tools.value.map(tool => tool.name));
const nameSet = computed(() => new Set(names.value));
const selected = computed(() => new Set(props.selection ?? names.value));
const missing = computed(() => (props.selection ?? []).filter(name => !nameSet.value.has(name)));
const selectedCount = computed(() => names.value.filter(name => selected.value.has(name)).length);
const hasList = computed(() => tools.value.length > 0 || missing.value.length > 0);

const riskOrder = ["destructive", "read", "write"];
const riskLabels = { destructive: "破坏性", read: "只读", write: "写入" };
function risk(tool) {
  if (tool.annotations?.destructiveHint === true) return "destructive";
  return tool.annotations?.readOnlyHint === true ? "read" : "write";
}

const trimmedQuery = computed(() => query.value.trim().toLowerCase());
const filteredTools = computed(() => {
  const keyword = trimmedQuery.value;
  if (!keyword) return tools.value;
  return tools.value.filter(tool =>
    [tool.name, tool.title, tool.description].some(
      field => typeof field === "string" && field.toLowerCase().includes(keyword),
    ),
  );
});

const groupedTools = computed(() => {
  const buckets = { destructive: [], read: [], write: [] };
  for (const tool of filteredTools.value) buckets[risk(tool)].push(tool);
  return riskOrder
    .filter(key => buckets[key].length > 0)
    .map(key => ({
      key,
      label: riskLabels[key],
      tools: buckets[key],
      selectedCount: buckets[key].filter(tool => selected.value.has(tool.name)).length,
    }));
});

async function detect() {
  loading.value = true;
  error.value = "";
  try {
    const result = await dataagentApi.detectMcpServer(props.serverId);
    if (result.status === "verified") tools.value = result.tools || [];
    else error.value = result.message || "工具检测失败";
  } catch {
    error.value = "无法获取工具列表";
  } finally {
    loading.value = false;
  }
}
onMounted(detect);

function changeMode(event) {
  const all = event.target.value === "all";
  expanded.value = !all;
  if (all) query.value = "";
  emit("change", all ? undefined : [...names.value].sort());
}
function toggle(name, checked) {
  const next = new Set(selected.value);
  if (checked) next.add(name);
  else next.delete(name);
  emit("change", [...next].sort());
}
function applyBulk(action) {
  const next = new Set(selected.value);
  for (const tool of filteredTools.value) {
    if (action === "all" || (action === "read" && risk(tool) === "read")) next.add(tool.name);
    else next.delete(tool.name);
  }
  emit("change", [...next].sort());
}
function toggleDescription(name) {
  const next = new Set(expandedDescs.value);
  if (next.has(name)) next.delete(name);
  else next.add(name);
  expandedDescs.value = next;
}
</script>

<style scoped>
.mcp-tools { flex: 1 0 100%; min-width: 0; margin: 0; padding: 0; border: 0; color: var(--secondary); font-size: 12px; overflow-wrap: anywhere; }
.mode { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px; margin-bottom: 6px; }
.summary, .error-row, .search-row, .bulk-actions { display: flex; align-items: center; gap: 8px; }
.picker-body { display: flex; flex-direction: column; gap: 6px; }
select, .tool-search {
  padding: 4px 7px; border: 1px solid var(--border); border-radius: 5px;
  font: inherit; color: var(--ink); background: var(--surface);
}
.tool-search { flex: 1; min-width: 0; }
.match-count { font-size: 11px; color: var(--muted); white-space: nowrap; }
.bulk-actions { gap: 10px; font-size: 11px; }
button { background: none; border: 0; padding: 0; color: var(--primary-dark); font: inherit; cursor: pointer; }
button:hover:not(:disabled) { text-decoration: underline; }
button:disabled { opacity: 0.45; cursor: not-allowed; }
.tool-list {
  max-height: 280px; overflow-y: auto; border: 1px solid var(--border);
  border-radius: 6px; background: var(--surface);
}
.empty-hint { padding: 6px 8px; color: var(--muted); }
.group-header {
  display: flex; align-items: center; justify-content: space-between; width: 100%;
  padding: 5px 8px; background: var(--soft); border-bottom: 1px solid var(--border);
  color: var(--secondary); font-size: 11px; text-align: left; position: sticky; top: 0; z-index: 1;
}
.group-header:hover:not(:disabled) { text-decoration: none; background: #f1f5f9; }
.tool-group + .tool-group .group-header { border-top: 1px solid var(--border); }
.group-header.static { cursor: default; }
.group-title { display: inline-flex; align-items: center; gap: 5px; font-weight: 500; }
.chevron { width: 10px; text-align: center; color: var(--muted); }
.group-label { padding: 0 5px; border-radius: 4px; }
.group-count { font-family: var(--mono); font-size: 11px; color: var(--muted); }
.tool {
  display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: start;
  gap: 7px; padding: 7px 8px; border-top: 1px solid var(--border);
}
.group-items > .tool:first-child, .missing-group > .tool:first-of-type { border-top: 0; }
.tool.readonly { grid-template-columns: minmax(0, 1fr) auto; }
.tool.missing, label.tool-head { cursor: pointer; }
.tool:hover { background: var(--soft); }
input[type="checkbox"] { margin: 2px 0; accent-color: var(--primary); cursor: pointer; }
.tool-body { min-width: 0; }
.tool-head { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 6px; }
strong { color: var(--ink); font-weight: 500; }
code, .description { font-size: 11px; }
code { font-family: var(--mono); }
.description {
  display: block; margin-top: 2px; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis; cursor: pointer;
}
.description.expanded { white-space: normal; overflow: visible; overflow-wrap: anywhere; }
.risk, .missing-tag { padding: 1px 5px; border-radius: 4px; font-size: 11px; white-space: nowrap; }
.missing-tag { color: var(--secondary); background: #f1f5f9; }
.read { color: var(--success); background: var(--success-soft); }
.write { color: var(--amber); background: var(--amber-soft); }
.destructive { color: var(--error); background: var(--error-soft); }
</style>
