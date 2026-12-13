<template>
  <fieldset class="mcp-tools" :aria-label="serverName + ' 工具'" :disabled="disabled">
    <div class="mode">
      <select :value="selection === undefined ? 'all' : 'selected'"
              :aria-label="serverName + ' 工具范围'"
              :disabled="loading || !!error" @change="changeMode">
        <option value="all">全部（含未来新增）</option>
        <option value="selected">仅选中</option>
      </select>
      <span v-if="loading" role="status">正在获取工具…</span>
      <span v-else-if="!error">已选 {{ selectedCount }} / {{ tools.length }}</span>
    </div>
    <div v-if="error" role="alert">
      {{ error }}
      <button type="button" @click="detect">重试</button>
    </div>
    <template v-else-if="!loading">
      <div v-if="!tools.length">未发现工具</div>
      <div class="tool-list">
        <label v-for="tool in tools" :key="tool.name" class="tool">
          <input type="checkbox" :checked="selected.has(tool.name)"
                 @change="toggle(tool.name, $event.target.checked)" />
          <span>
            <strong>{{ tool.title || tool.name }}</strong>
            <code v-if="tool.title && tool.title !== tool.name">{{ tool.name }}</code>
            <span v-if="tool.description" class="description">{{ tool.description }}</span>
          </span>
          <span class="risk" :class="risk(tool)">{{ riskLabels[risk(tool)] }}</span>
        </label>
        <label v-for="name in missing" :key="name" class="tool">
          <input type="checkbox" checked @change="toggle(name, false)" />
          <code>{{ name }}</code>
          <span>未发现</span>
        </label>
      </div>
    </template>
  </fieldset>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import { dataagentApi } from "@/api/dataagent";

const props = defineProps({
  serverId: { type: String, required: true },
  serverName: { type: String, required: true },
  selection: Array,
  disabled: Boolean,
});
const emit = defineEmits(["change"]);
const loading = ref(true);
const error = ref("");
const tools = ref([]);
const names = computed(() => tools.value.map(tool => tool.name));
const selected = computed(() => new Set(props.selection ?? names.value));
const missing = computed(() => (props.selection ?? []).filter(name => !names.value.includes(name)));
const selectedCount = computed(() => selected.value.size - missing.value.length);

const riskLabels = { destructive: "破坏性", read: "只读", write: "写入" };
function risk(tool) {
  if (tool.annotations?.destructiveHint === true) return "destructive";
  return tool.annotations?.readOnlyHint === true ? "read" : "write";
}

async function detect() {
  loading.value = true;
  error.value = "";
  try {
    const result = await dataagentApi.detectMcpServer(props.serverId);
    if (result.status === "verified") tools.value = result.tools;
    else error.value = result.message || "工具检测失败";
  } catch {
    error.value = "无法获取工具列表";
  } finally {
    loading.value = false;
  }
}
onMounted(detect);

function changeMode(event) {
  emit("change", event.target.value === "all" ? undefined : [...names.value].sort());
}
function toggle(name, checked) {
  const next = new Set(selected.value);
  if (checked) next.add(name);
  else next.delete(name);
  emit("change", [...next].sort());
}
</script>

<style scoped>
.mcp-tools {
  flex: 1 0 100%;
  min-width: 0;
  margin: 0;
  padding: 0;
  border: 0;
  color: var(--secondary);
  font-size: 12px;
  overflow-wrap: anywhere;
}
.mode {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 6px;
}
select {
  padding: 4px 6px;
  border: 1px solid var(--border);
  border-radius: 5px;
  font: inherit;
  color: var(--ink);
  background: var(--surface);
}
button {
  background: none;
  border: 0;
  color: var(--primary-dark);
  cursor: pointer;
}
.tool-list {
  max-height: 260px;
  overflow-y: auto;
}
.tool {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: start;
  gap: 7px;
  padding: 8px 4px;
  cursor: pointer;
  border-top: 1px solid var(--border);
}
.tool:hover {
  background: var(--soft);
}
input {
  margin: 2px 0;
  accent-color: var(--primary);
}
strong {
  color: var(--ink);
  font-weight: 500;
}
code, .description {
  display: block;
  font-size: 11px;
}
code {
  font-family: var(--mono);
}
.risk {
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 11px;
}
.read { color: var(--success); background: var(--success-soft); }
.write { color: var(--amber); background: var(--amber-soft); }
.destructive { color: var(--error); background: var(--error-soft); }
</style>
