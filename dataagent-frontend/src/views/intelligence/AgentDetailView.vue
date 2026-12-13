<template>
  <section class="agent-workbench">
    <main class="workspace-main">
      <header class="workspace-head">
        <div class="head-main">
          <button
            class="back icon-button"
            aria-label="返回智能体列表"
            @click="goBack"
          >
            <Icon name="arrow-left" />
          </button>
          <div class="agent-avatar"><Icon name="spark" /></div>
          <div class="title-row">
            <h1>{{ form.name || "智能体" }}</h1>
            <span
              class="badge"
              :class="dirty || draft.has_changes ? 'amber' : 'green'"
              >{{
                !canManage
                  ? "只读"
                  : dirty || draft.has_changes
                    ? "未发布修改"
                    : "已发布"
              }}</span
            >
          </div>
        </div>
        <div class="head-actions">
          <el-popover
            v-if="!loading && !loadError && (canManage || canConfigureMcp)"
            v-model:visible="mcpMenuOpen"
            role="dialog"
            title="更多操作"
            popper-class="agent-actions-popover"
            placement="bottom-end"
            trigger="click"
            :teleported="false"
            :width="210"
          >
            <template #reference>
              <button
                type="button"
                class="icon-button mcp-popover-trigger"
                aria-label="智能体更多操作"
                title="更多操作"
              >
                <MoreFilled aria-hidden="true" />
              </button>
            </template>
            <div class="mcp-popover">
              <div v-if="canManage" class="mcp-access-control">
                <label for="remote-mcp-switch">MCP 访问</label>
                <button
                  id="remote-mcp-switch"
                  type="button"
                  role="switch"
                  class="mcp-access-switch"
                  aria-label="MCP 访问"
                  :aria-checked="draft.remote_mcp_enabled"
                  :disabled="busy || !draft.published_version"
                  :aria-disabled="switchingMcp || undefined"
                  :title="draft.published_version ? '开关立即生效' : '发布后可开启'"
                  @click="toggleRemoteMcp"
                />
              </div>
              <el-button v-if="canConfigureMcp" text class="mcp-config-action" @click="openMcpConfig">
                MCP 配置
              </el-button>
            </div>
          </el-popover>
          <template v-if="canManage">
            <button
              v-if="dirty"
              class="button secondary"
              :disabled="busy || loading || !!loadError"
              @click="handleSave()"
            >
              <Icon name="save" />{{ saving ? "保存中…" : "保存草稿" }}
            </button>
            <button
              class="button primary"
              :disabled="!canPublish || busy || running"
              @click="openPublish"
            >
              <Icon name="publish" />发布<span class="version-mini"
                >v{{ nextVersion }}</span
              >
            </button>
          </template>
          <button
            v-else
            class="button primary"
            :disabled="loading || !!loadError"
            @click="openChat"
          >
            <Icon name="chat" />开启对话
          </button>
        </div>
      </header>
      <ChatMcpConfigDialog
        v-if="mcpConfigOpen"
        v-model="mcpConfigOpen"
        :agent-id="agentId"
      />
      <div v-if="loading" class="load-state" role="status">正在加载智能体…</div>
      <div v-else-if="loadError" class="load-state" role="alert">
        <p>{{ loadError }}</p>
        <button class="button secondary" @click="loadDetail">重新加载</button>
      </div>
      <template v-else>
        <div class="workbench">
          <section class="panel prompt-panel" aria-labelledby="prompt-title">
            <header class="panel-head">
              <div>
                <Icon name="file" />
                <h2 id="prompt-title">提示词</h2>
              </div>
            </header>
            <div class="prompt-body">
              <details class="builtin-section" open>
                <summary>
                  <span><Icon name="lock" />平台约束</span
                  ><span class="readonly-label"
                    >只读<Icon name="chevron" class="small"
                  /></span>
                </summary>
                <pre
                  class="builtin-content"
                  tabindex="0"
                  aria-label="平台约束，只读"
                  >{{ builtinPrompt }}</pre>
              </details>
              <div class="custom-section">
                <div class="section-title">
                  <h3>角色设定</h3>
                  <span class="badge" :class="canManage ? 'blue' : 'neutral'">{{
                    canManage ? "可编辑" : "只读"
                  }}</span>
                </div>
                <div class="prompt-editor">
                  <label for="custom-prompt" class="sr-only">角色设定</label
                  ><textarea
                    id="custom-prompt"
                    v-model="form.system_prompt"
                    :readonly="!canManage || publishing"
                    spellcheck="false"
                    placeholder="设置智能体角色、工作方式和表达偏好…"
                  ></textarea>
                  <div class="editor-foot">
                    {{ form.system_prompt.length }} 字
                  </div>
                </div>
              </div>
            </div>
          </section>
          <section class="panel config-panel" aria-labelledby="config-title">
            <header class="panel-head">
              <div>
                <Icon name="settings" />
                <h2 id="config-title">智能体配置</h2>
              </div>
            </header>
            <fieldset class="config-scroll" :disabled="!canManage">
              <section class="config-section">
                <h3>基础信息</h3>
                <label class="field-label" for="agent-name">智能体名称</label
                ><input
                  id="agent-name"
                  v-model="form.name"
                  maxlength="128"
                /><label class="field-label" for="description">描述</label
                ><textarea
                  id="description"
                  v-model="form.description"
                  rows="2"
                ></textarea>
              </section>
              <section
                v-for="kind in ['skills', 'mcp']"
                :key="kind"
                class="config-section"
              >
                <div class="section-title">
                  <h3>
                    <Icon :name="kind === 'skills' ? 'layers' : 'plug'" />{{
                      kind === "skills" ? "Skills" : "MCP"
                    }}<span class="count">{{
                      selectedResources(kind).length
                    }}</span>
                  </h3>
                  <button
                    v-if="canManage"
                    type="button"
                    class="text-button"
                    :aria-label="
                      kind === 'skills' ? '配置 Skills' : '配置 MCP'
                    "
                    :disabled="publishing"
                    :aria-expanded="activeResourcePicker === kind"
                    @click="
                      activeResourcePicker =
                        activeResourcePicker === kind ? '' : kind
                    "
                  >
                    <Icon name="plus" class="small" />配置
                  </button>
                </div>
                <div class="resource-list">
                  <div
                    v-for="item in selectedResources(kind)"
                    :key="item.id"
                    class="resource-row"
                    :class="{ 'mcp-row': kind === 'mcp' }"
                  >
                    <div
                      class="resource-icon"
                      :class="kind === 'skills' ? 'purple' : 'blue'"
                    >
                      <Icon :name="kind === 'skills' ? 'layers' : 'plug'" />
                    </div>
                    <div class="resource-copy">
                      <strong>{{ item.name }}</strong>
                      <p v-if="item.description">{{ item.description }}</p>
                    </div>
                    <button
                      v-if="canManage"
                      class="icon-button"
                      :aria-label="`移除 ${item.name}`"
                      @click="removeResource(kind, item.id)"
                    >
                      <Icon name="x" class="small" />
                    </button>
                    <McpToolSelection
                      v-if="canManage && kind === 'mcp'"
                      :key="form.agent_id + ':' + item.id"
                      :server-id="item.id"
                      :server-name="item.name"
                      :selection="Object.hasOwn(form.mcp_tool_selection, item.id)
                        ? form.mcp_tool_selection[item.id] : undefined"
                      :disabled="publishing"
                      @change="setMcpTools(item.id, $event)"
                    />
                  </div>
                  <p
                    v-if="!selectedResources(kind).length"
                    class="resource-empty"
                  >
                    尚未配置
                  </p>
                </div>
                <div
                  v-if="canManage && activeResourcePicker === kind"
                  class="resource-add-row"
                >
                  <el-select
                    class="resource-add"
                    :model-value="null"
                    filterable
                    :aria-label="
                      kind === 'skills' ? '添加 Skill' : '添加 MCP'
                    "
                    :placeholder="
                      availableResources(kind).length
                        ? kind === 'skills'
                          ? '选择 Skill'
                          : '选择 MCP'
                        : '暂无可添加项'
                    "
                    :disabled="publishing || !availableResources(kind).length"
                    @change="addResource(kind, $event)"
                  >
                    <template #prefix
                      ><Icon name="plus" class="small"
                    /></template>
                    <el-option
                      v-for="item in availableResources(kind)"
                      :key="item.id"
                      :value="item.id"
                      :label="item.name"
                    />
                  </el-select>
                  <button
                    type="button"
                    class="icon-button"
                    :aria-label="
                      kind === 'skills' ? '关闭 Skills 选择' : '关闭 MCP 选择'
                    "
                    @click="activeResourcePicker = ''"
                  >
                    <Icon name="x" class="small" />
                  </button>
                </div>
              </section>
              <details v-if="canManage" class="config-section advanced-details">
                <summary>
                  <h3><Icon name="lock" />可见范围</h3>
                  <Icon name="chevron" class="small" />
                </summary>
                <label class="field-label" for="visibility">谁可以使用</label
                  ><select id="visibility" v-model="form.visibility.mode">
                    <option value="all">全部用户</option>
                    <option value="selected">指定用户或角色</option>
                  </select>
                  <template v-if="form.visibility.mode === 'selected'">
                    <label class="field-label" for="visible-users"
                      >授权用户</label
                    ><el-select
                      id="visible-users"
                      v-model="grantUserIds"
                      multiple
                      filterable
                      remote
                      :remote-method="searchGrantUsers"
                      :loading="grantUserLoading"
                      placeholder="从平台用户库搜索并选择"
                      style="width: 100%"
                      ><el-option
                        v-for="user in grantUserOptions"
                        :key="user.id"
                        :value="user.id"
                        :label="grantUserLabel(user)" /></el-select>
                    <label class="field-label" for="visible-roles"
                      >授权角色</label
                    ><el-select
                      id="visible-roles"
                      v-model="grantRoleIds"
                      multiple
                      filterable
                      placeholder="选择授权角色"
                      style="width: 100%"
                      ><el-option
                        v-for="role in grantRoleOptions"
                        :key="role.id"
                        :value="role.id"
                        :label="`${role.name} (${role.role_key})`" /></el-select>
                    <div class="grant-actions">
                      <el-button
                        size="small"
                        type="primary"
                        :loading="savingGrants"
                        data-testid="save-agent-grants"
                        @click="saveGrants"
                      >
                        保存授权
                      </el-button>
                      <span class="grant-hint">独立于草稿保存与发布，保存后立即生效。</span>
                    </div>
                  </template>
              </details>
              <details class="config-section advanced-details">
                <summary>
                  <h3><Icon name="chat" />预设问题</h3>
                  <Icon name="chevron" class="small" />
                </summary>
                <template
                  v-for="(_, index) in form.preset_questions"
                  :key="index"
                  ><label class="field-label" :for="`preset-${index}`"
                    >问题 {{ index + 1 }}</label
                  ><input
                    :id="`preset-${index}`"
                    v-model="form.preset_questions[index]"
                    maxlength="200"
                    placeholder="添加预设问题（可选）"
                /></template>
              </details>
              <details class="config-section advanced-details">
                <summary>
                  <h3>
                    <Icon name="code" />沙箱工具<span class="count">{{
                      form.sandbox_tools.length
                        ? `${form.sandbox_tools.length}/${SANDBOX_TOOLS.length}`
                        : "全部"
                    }}</span>
                  </h3>
                  <Icon name="chevron" class="small" />
                </summary>
                <p class="sandbox-tools-hint">
                  勾选智能体可以使用的沙箱工具，全部勾选即不限制。挂载了 Skill
                  时始终保留 read；需要运行 Skill 脚本时请保留 bash。
                </p>
                <div class="sandbox-tools" role="group" aria-label="沙箱工具">
                  <label
                    v-for="tool in SANDBOX_TOOLS"
                    :key="tool.name"
                    class="sandbox-tool"
                    ><input
                      type="checkbox"
                      :data-tool="tool.name"
                      :checked="sandboxToolEnabled(tool.name)"
                      @change="toggleSandboxTool(tool.name, $event)"
                    /><code>{{ tool.name }}</code
                    ><span>{{ tool.label }}</span></label
                  >
                </div>
              </details>
              <details class="config-section advanced-details last-section">
                <summary>
                  <h3><Icon name="settings" />高级设置</h3>
                  <Icon name="chevron" class="small" />
                </summary>
                <label class="field-label" for="max-turns"
                  >每次任务最大模型轮数（0 继承全局默认）</label
                ><input
                  id="max-turns"
                  v-model.number="form.max_turns"
                  type="number"
                  min="0"
                  max="200"
                /><label class="field-label" for="plan-timeout"
                  >计划等待超时后</label
                ><select id="plan-timeout" v-model="form.plan_timeout_action">
                  <option value="park">继续等待用户确认</option>
                  <option value="approve">自动执行计划</option>
                </select><template v-if="canManage"
                  ><label class="field-label" for="env-vars"
                    >环境变量 JSON</label
                  ><textarea
                    id="env-vars"
                    v-model="envVarsText"
                    class="mono"
                    rows="3"
                    spellcheck="false"
                  ></textarea>
                </template>
              </details>
              <AgentExperienceCards v-if="canManage" :agent-id="agentId" :agent-name="form.name" />
            </fieldset>
          </section>
          <section class="panel preview-panel" aria-labelledby="preview-title" :style="{ '--preview-composer-height': `${previewComposerHeight}px` }">
            <header class="panel-head">
              <div>
                <Icon name="chat" />
                <h2 id="preview-title">预览与调试</h2>
              </div>
              <button
                v-if="canManage"
                class="icon-button preview-reset"
                :disabled="running || sending || clearing || !previewTopicId"
                aria-label="清空调试对话"
                title="清空当前调试对话（预览对话不进入正式历史）"
                @click="resetPreview"
              >
                <Icon name="debug" />
                <span>{{ clearing ? "清空中…" : "清空调试" }}</span>
              </button>
            </header>
            <div class="preview-tabs" role="tablist">
              <button
                v-for="tab in [
                  { key: 'preview', label: '对话预览' },
                  { key: 'debug', label: '运行调试' },
                ]"
                :key="tab.key"
                class="tab"
                :class="{ active: previewTab === tab.key }"
                role="tab"
                :aria-selected="previewTab === tab.key"
                @click="previewTab = tab.key"
              >
                {{ tab.label }}</button
              ><span class="run-badge" :class="runBadgeClass">{{
                runLabel
              }}</span>
            </div>
            <div class="preview-viewport">
              <dataagent-conversation
                v-if="canManage"
                :key="conversationKey"
                ref="conversationRef"
                class="preview-conversation conversation-surface"
                :class="{ 'debug-hidden': previewTab !== 'preview' }"
                :endpoint="previewTopicId"
                :transportFactory.prop="previewTransportFactory"
                :endpointResolver.prop="resolvePreviewEndpoint"
                :composerConfig.prop="previewComposerConfig"
                :beforeSend.prop="beforePreviewSend"
                :disabled="busy || sending"
                placeholder="输入调试问题…（输入 / 调用技能）"
                @dataagent-run-change="onRunChange"
                @dataagent-composer-resize="event => { if (event.detail?.height) previewComposerHeight = event.detail.height }"
                @dataagent-complete="onComplete"
                @dataagent-error="onConversationError"
              >
                <div slot="empty" class="welcome">
                  <div class="welcome-avatar"><Icon name="spark" /></div>
                  <h3>{{ form.name }}</h3>
                  <p v-if="form.description">{{ form.description }}</p>
                  <div class="quick-questions">
                    <button
                      v-for="question in form.preset_questions.filter(Boolean)"
                      :key="question"
                      class="quick-question"
                      :disabled="sending || running || !hasModels"
                      @click="sendPreview(question)"
                    >
                      {{ question }}<Icon name="chevron" />
                    </button>
                  </div>
                </div>
              </dataagent-conversation>
              <div v-else class="chat-content">
                <div class="welcome">
                  <div class="welcome-avatar"><Icon name="spark" /></div>
                  <h3>{{ form.name }}</h3>
                  <p>{{ form.description }}</p>
                  <button class="button primary" @click="openChat">
                    开启对话
                  </button>
                </div>
              </div>
              <div
                v-show="canManage && previewTab === 'debug'"
                class="debug-content"
                role="tabpanel"
              >
                <div class="debug-head">
                  <span class="field-label">本次草稿运行记录</span
                  ><span v-if="activeTaskId" class="badge neutral">{{
                    engineKind || (running ? "运行中" : "已结束")
                  }}</span>
                </div>
                <div v-if="!records.length" class="debug-empty">
                  <Icon name="code" />
                  <h3>暂无运行记录</h3>
                </div>
                <ol v-else class="trace-list">
                  <li
                    v-for="record in debugRecords"
                    :key="record.seq_id"
                    class="trace-item"
                    :class="{ error: record.event_type?.includes('error') }"
                  >
                    <span class="trace-icon"
                      ><Icon
                        :name="
                          record.event_type?.includes('error')
                            ? 'error'
                            : 'check'
                        "
                    /></span>
                    <div class="trace-title">
                      {{ recordLabel(record) }}<span>#{{ record.seq_id }}</span>
                    </div>
                    <details class="trace-detail">
                      <summary>查看详情</summary>
                      <pre>{{
                        JSON.stringify(
                          record.data || record.payload || record,
                          null,
                          2,
                        )
                      }}</pre>
                    </details>
                  </li>
                </ol>
              </div>
            </div>
            <div
              v-if="verdict"
              class="debug-verdict"
              :class="verdictClass"
              role="status"
            >
              <Icon name="info" class="small" />{{ verdict }}
            </div>
          </section>
        </div>
      </template>
    </main>
    <dialog
      ref="publishDialog"
      class="publish-dialog"
      aria-labelledby="publish-title"
      @cancel="publishAck = false"
    >
      <button
        class="icon-button dialog-close"
        aria-label="关闭发布确认"
        :disabled="publishing"
        @click="publishDialog.close()"
      >
        <Icon name="x" />
      </button>
      <div class="dialog-icon"><Icon name="publish" /></div>
      <h2 id="publish-title">确认发布智能体</h2>
      <p class="dialog-description">发布后，新对话使用当前草稿。</p>
      <dl class="publish-summary">
        <div>
          <dt>智能体</dt>
          <dd>{{ form.name }}</dd>
        </div>
        <div>
          <dt>发布版本</dt>
          <dd>v{{ nextVersion }}</dd>
        </div>
        <div>
          <dt>可见范围</dt>
          <dd>{{ visibilityLabel }}</dd>
        </div>
        <div>
          <dt>配置内容</dt>
          <dd>
            {{ form.skill_folders.length }} Skills ·
            {{ form.mcp_server_ids.length }} MCP
          </dd>
        </div>
        <div>
          <dt>调试状态</dt>
          <dd :class="{ 'success-text': runLabel === '调试完成' }">{{ runLabel }}</dd>
        </div>
      </dl>
      <label class="confirm-checkbox"
        ><input v-model="publishAck" type="checkbox" /><span
          >已检查配置，确认发布</span
        ></label
      >
      <p class="publish-warning">
        <Icon name="info" class="small" />已有对话继续使用原版本。
      </p>
      <div class="dialog-actions">
        <button
          class="button secondary"
          :disabled="publishing"
          @click="publishDialog.close()"
        >
          继续编辑</button
        ><button
          class="button primary"
          :disabled="!publishAck || !canPublish || publishing"
          @click="handlePublish"
        >
          {{ publishing ? "发布中…" : `确认发布 v${nextVersion}` }}
        </button>
      </div>
    </dialog>
  </section>
</template>

<script setup>
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  watch,
} from "vue";
import {
  onBeforeRouteLeave,
  onBeforeRouteUpdate,
  useRoute,
  useRouter,
} from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { MoreFilled } from "@element-plus/icons-vue";
import { dataagentApi } from "@/api/dataagent";
import { createNl2SqlApiClient, DATAAGENT_CLIENT_HEADERS } from "@/api/nl2sql";
import { useAuthStore } from "@/stores/auth";
import { withAgentContext } from "@/router/agentContext";
import { createNl2SqlTransport } from "./nl2sqlTransport";
import { PERMISSION_MODE_OPTIONS } from "./permissionModes";
import Icon from "./AgentWorkbenchIcon.vue";
import McpToolSelection from "./McpToolSelection.vue";
import ChatMcpConfigDialog from "./ChatMcpConfigDialog.vue";
import AgentExperienceCards from "@/components/experience/AgentExperienceCards.vue";
import { buildCommands } from "@opendataagent/agent-conversation";

const route = useRoute(),
  router = useRouter(),
  authStore = useAuthStore();
const canManage = computed(() => authStore.isAdmin);
const api = createNl2SqlApiClient({
  defaultHeaders: DATAAGENT_CLIENT_HEADERS,
  getSessionToken: () => authStore.sessionToken,
  onUnauthorized: () => {
    authStore.clearSession();
    if (route.name !== "Login") {
      router.push({ path: "/login", query: { redirect: route.fullPath } });
    }
  },
});
const agentId = computed(() => String(route.params.agentId || ""));
const loading = ref(true),
  loadError = ref(""),
  saving = ref(false),
  publishing = ref(false),
  sending = ref(false),
  clearing = ref(false);
const busy = computed(() => saving.value || publishing.value || clearing.value);
const form = reactive({
  agent_id: "",
  name: "",
  description: "",
  system_prompt: "",
  mcp_server_ids: [],
  mcp_tool_selection: {},
  skill_folders: [],
  sandbox_tools: [],
  max_turns: 0,
  plan_timeout_action: "park",
  env_vars: {},
  visibility: { mode: "all" },
  preset_questions: ["", "", ""],
  is_default: false,
});
const draft = reactive({
  revision: 1,
  published_version: 0,
  has_changes: false,
  can_publish: false,
  preview_status: null,
  remote_mcp_enabled: false,
  remote_mcp_path: "",
});
const switchingMcp = ref(false);
const mcpMenuOpen = ref(false);
const mcpConfigOpen = ref(false);
const canConfigureMcp = computed(() => Boolean(draft.remote_mcp_path));
const builtinPrompt = ref(""),
  envVarsText = ref("{}"),
  baseline = ref("");
const capabilities = reactive({ skills: [], mcp_servers: [] });
const activeResourcePicker = ref("");
const grantUserOptions = ref([]),
  grantUserLoading = ref(false),
  grantRoleOptions = ref([]),
  grantUserIds = ref([]),
  grantRoleIds = ref([]),
  savingGrants = ref(false);
const previewComposerHeight = ref(130);
const previewTopicId = ref(""),
  conversationKey = ref(0),
  conversationRef = ref(null),
  previewTab = ref("preview"),
  records = ref([]),
  activeTaskId = ref(""),
  runStatus = ref(""),
  previewRevision = ref(0),
  previewPermissionMode = ref("default"),
  previewError = ref("");
const publishDialog = ref(null),
  publishAck = ref(false);
const runtimeConfig = ref({});
const previewProviders = computed(() => (runtimeConfig.value.providers || []).map(provider => ({
  ...provider,
  provider_id: provider.id || provider.provider_id,
  models: (provider.models || []).map(model => typeof model === 'string' ? model : model.name),
})));
const hasModels = computed(() => previewProviders.value.some(provider => provider.enabled !== false && provider.models.length));
const previewComposerConfig = computed(() => ({
  providers: previewProviders.value,
  default_provider_id: runtimeConfig.value.default_provider_id,
  default_model: runtimeConfig.value.default_model,
  defaultContextWindow: runtimeConfig.value.default_context_window,
  permissionModes: PERMISSION_MODE_OPTIONS,
  permissionMode: previewPermissionMode.value,
  slashCommands: buildCommands(form.skill_folders),
  uploadBeforeConversation: true,
}));
const nextVersion = computed(() => Number(draft.published_version || 0) + 1);
const visibilityLabel = computed(
  () =>
    ({ all: "全部用户", selected: "指定用户" })[
      form.visibility.mode
    ],
);
const editorState = () =>
  JSON.stringify({
    form,
    env: envVarsText.value,
  });
const dirty = computed(
  () => !!baseline.value && editorState() !== baseline.value,
);
const running = computed(() =>
  ["queued", "running", "waiting_input", "waiting_permission"].includes(
    runStatus.value,
  ),
);
const canPublish = computed(
  () =>
    canManage.value &&
    !dirty.value &&
    draft.can_publish &&
    !loading.value &&
    !busy.value &&
    !running.value &&
    !sending.value,
);
const runLabel = computed(() =>
  dirty.value ||
  (previewRevision.value && previewRevision.value !== draft.revision)
    ? "需重新调试"
    : running.value
      ? "运行中"
      : sending.value
        ? "提交中"
        : previewError.value ||
            ["failed", "cancelled"].includes(runStatus.value)
          ? "调试未通过"
          : draft.preview_status === "finished"
            ? "调试完成"
            : "待调试",
);
const runBadgeClass = computed(() =>
  runLabel.value === "调试完成"
    ? "success"
    : runLabel.value === "运行中"
      ? "running"
      : runLabel.value === "调试未通过"
        ? "error"
        : "",
);
const verdictClass = computed(() =>
  dirty.value ||
  (previewRevision.value && previewRevision.value !== draft.revision)
    ? "stale"
    : previewError.value || ["failed", "cancelled"].includes(runStatus.value)
      ? "error"
      : draft.preview_status === "finished"
        ? "success"
        : "",
);
const verdict = computed(() =>
  !canManage.value
    ? ""
    : (dirty.value && (activeTaskId.value || draft.preview_status)) ||
        (previewRevision.value && previewRevision.value !== draft.revision)
      ? "草稿已变更，请重新调试。"
      : previewError.value ||
        (runStatus.value === "cancelled"
          ? "调试已停止。"
          : runStatus.value === "failed"
            ? "调试失败，请查看运行记录。"
            : draft.preview_status === "finished" && draft.has_changes
              ? "调试完成，可以确认发布。"
              : ""),
);
const debugRecords = computed(() =>
  records.value.filter(
    (r) =>
      !["content.delta", "text.delta", "thinking.delta"].includes(r.event_type),
  ),
);
const engineKind = computed(
  () => records.value.find((r) => r.engine_kind)?.engine_kind || "",
);
const recordLabel = (record) =>
  record.data?.tool_name ||
  record.data?.name ||
  record.event_type ||
  record.record_type ||
  "运行事件";

const notifyError = (error, fallback) => {
  if (!error?.__odwNotified)
    ElMessage.error(
      error?.response?.data?.detail || error?.message || fallback,
    );
};
// Pi sandbox tools; an empty sandbox_tools list means all of them.
const SANDBOX_TOOLS = [
  { name: "bash", label: "执行命令" },
  { name: "read", label: "读取文件" },
  { name: "write", label: "写入文件" },
  { name: "edit", label: "编辑文件" },
  { name: "ls", label: "列出目录" },
  { name: "find", label: "查找文件" },
  { name: "grep", label: "搜索内容" },
];
const sandboxToolEnabled = (name) =>
  !form.sandbox_tools.length || form.sandbox_tools.includes(name);
function toggleSandboxTool(name, event) {
  const enabled = SANDBOX_TOOLS.map((tool) => tool.name).filter((tool) =>
    tool === name ? event.target.checked : sandboxToolEnabled(tool),
  );
  if (!enabled.length) {
    event.target.checked = true;
    ElMessage.warning("至少保留一个沙箱工具");
    return;
  }
  form.sandbox_tools = enabled.length === SANDBOX_TOOLS.length ? [] : enabled;
}
function applyAgent(agent) {
  Object.assign(form, {
    ...agent,
    visibility: {
      mode: agent.visibility?.mode || "all",
    },
    env_vars: agent.env_vars || {},
    mcp_tool_selection: agent.mcp_tool_selection || {},
    sandbox_tools: agent.sandbox_tools || [],
    plan_timeout_action: agent.plan_timeout_action || "park",
    preset_questions: [
      agent.preset_questions?.[0] || "",
      agent.preset_questions?.[1] || "",
      agent.preset_questions?.[2] || "",
    ],
  });
  // Metadata is separate from the editable configuration.
  for (const key of [
    "revision",
    "published_version",
    "has_changes",
    "can_publish",
    "preview_task_id",
    "preview_topic_id",
    "preview_status",
    "remote_mcp_enabled",
    "remote_mcp_path",
  ])
    delete form[key];
  envVarsText.value = JSON.stringify(form.env_vars, null, 2);
  syncDraft(agent);
  baseline.value = editorState();
}
function syncDraft(agent) {
  for (const key of [
    "revision",
    "published_version",
    "has_changes",
    "can_publish",
    "preview_status",
    "remote_mcp_enabled",
    "remote_mcp_path",
  ])
    if (key in agent) draft[key] = agent[key];
}
function buildPayload() {
  if (!form.name.trim()) throw new Error("请输入智能体名称");
  let env;
  try {
    env = JSON.parse(envVarsText.value || "{}");
  } catch {
    throw new Error("环境变量必须是合法 JSON");
  }
  if (!env || Array.isArray(env) || typeof env !== "object")
    throw new Error("环境变量必须是 JSON 对象");
  return {
    name: form.name,
    description: form.description,
    system_prompt: form.system_prompt,
    mcp_server_ids: [...form.mcp_server_ids],
    mcp_tool_selection: { ...form.mcp_tool_selection },
    skill_folders: [...form.skill_folders],
    sandbox_tools: [...form.sandbox_tools],
    max_turns: Number(form.max_turns || 0),
    plan_timeout_action: form.plan_timeout_action || "park",
    env_vars: env,
    visibility: {
      mode: form.visibility.mode || "all",
    },
    preset_questions: form.preset_questions
      .map((q) => q.trim())
      .filter(Boolean),
    expected_revision: draft.revision,
  };
}
// MCP access is not part of the draft: the switch acts on the published assistant at once.
async function toggleRemoteMcp() {
  if (switchingMcp.value) return;
  const generation = loadGeneration;
  switchingMcp.value = true;
  try {
    const updated = await dataagentApi.setAgentRemoteMcp(agentId.value, !draft.remote_mcp_enabled);
    if (generation !== loadGeneration) return;
    syncDraft(updated);
    ElMessage.success(draft.remote_mcp_enabled ? "已开启 MCP 访问" : "已关闭 MCP 访问");
  } catch (error) {
    notifyError(error, "切换 MCP 访问失败");
  } finally {
    switchingMcp.value = false;
  }
}
function openMcpConfig() {
  mcpMenuOpen.value = false;
  mcpConfigOpen.value = true;
}

async function handleSave(silent = false) {
  if (!canManage.value || busy.value) return false;
  saving.value = true;
  try {
    const stateAtSave = editorState(),
      payload = buildPayload(),
      oldRevision = draft.revision,
      generation = loadGeneration;
    const saved = await dataagentApi.updateAgent(form.agent_id, payload);
    if (generation !== loadGeneration) return false;
    if (editorState() === stateAtSave) applyAgent(saved);
    else {
      syncDraft(saved);
      baseline.value = stateAtSave;
    }
    if (saved.revision !== oldRevision && !running.value) detachPreview(false);
    if (!silent) ElMessage.success("草稿已保存");
    return true;
  } catch (error) {
    notifyError(error, "保存失败");
    return false;
  } finally {
    saving.value = false;
  }
}
let loadGeneration = 0;
async function loadDetail() {
  const generation = ++loadGeneration;
  loading.value = true;
  loadError.value = "";
  try {
    const results = await Promise.all([
      canManage.value
        ? dataagentApi.getAgentDraft(agentId.value)
        : dataagentApi.getAgentProfile(agentId.value),
      dataagentApi.getAgentBuiltinPrompt(),
      ...(canManage.value
        ? [
            dataagentApi.getAgentCapabilities(),
            api.runtimeApi.getConfig(),
          ]
        : []),
    ]);
    if (generation !== loadGeneration) return;
    const [agent, prompt, caps, runtime] = results;
    builtinPrompt.value = prompt.content;
    if (canManage.value) {
      Object.assign(capabilities, caps);
      runtimeConfig.value = runtime;
    }
    applyAgent(agent);
    if (canManage.value && agent.preview_topic_id) {
      const previewTopic = await api.topicApi
        ?.getTopic?.(agent.preview_topic_id)
        .catch(() => null);
      if (generation !== loadGeneration) return;
      previewPermissionMode.value = previewTopic?.permission_mode || "default";
      previewRevision.value = agent.revision;
      previewTopicId.value = agent.preview_topic_id;
      activeTaskId.value = agent.preview_task_id || "";
    } else {
      previewPermissionMode.value = "default";
    }
    if (canManage.value) loadGrantsAndPickers();
  } catch (error) {
    if (generation !== loadGeneration) return;
    loadError.value =
      error?.response?.data?.detail || error?.message || "加载失败";
  } finally {
    if (generation === loadGeneration) loading.value = false;
  }
}
async function loadGrantsAndPickers() {
  if (!canManage.value) return;
  try {
    const [grantsRes, rolesRes] = await Promise.all([
      dataagentApi.getAgentGrants(agentId.value).catch(() => ({ users: [], roles: [] })),
      dataagentApi.listRoles().catch(() => ({ items: [] })),
    ]);
    const grantedUsers = Array.isArray(grantsRes?.users) ? grantsRes.users : [];
    const grantedRoles = Array.isArray(grantsRes?.roles) ? grantsRes.roles : [];
    grantUserIds.value = grantedUsers.map((u) => u.id);
    grantRoleIds.value = grantedRoles.map((r) => r.id);
    grantUserOptions.value = grantedUsers;
    const allRoles = Array.isArray(rolesRes?.items) ? rolesRes.items : (Array.isArray(rolesRes) ? rolesRes : []);
    grantRoleOptions.value = allRoles.filter((r) => r.role_key !== "admin");
    await searchGrantUsers("");
  } catch {
    // non-fatal
  }
}
async function searchGrantUsers(keyword = "") {
  if (!canManage.value) return;
  grantUserLoading.value = true;
  try {
    const result = await dataagentApi.listUsers({ keyword, page: 1, page_size: 50 });
    const fetched = Array.isArray(result?.items) ? result.items : [];
    const byId = new Map();
    for (const u of grantUserOptions.value) {
      if (grantUserIds.value.includes(u.id)) byId.set(u.id, u);
    }
    for (const u of fetched) byId.set(u.id, u);
    grantUserOptions.value = Array.from(byId.values());
  } catch {
    // keep current options
  } finally {
    grantUserLoading.value = false;
  }
}
async function saveGrants() {
  if (!canManage.value || savingGrants.value) return;
  savingGrants.value = true;
  try {
    const updated = await dataagentApi.setAgentGrants(form.agent_id || agentId.value, {
      user_ids: grantUserIds.value,
      role_ids: grantRoleIds.value,
    });
    const grantedUsers = Array.isArray(updated?.users) ? updated.users : [];
    const grantedRoles = Array.isArray(updated?.roles) ? updated.roles : [];
    grantUserIds.value = grantedUsers.map((u) => u.id);
    grantRoleIds.value = grantedRoles.map((r) => r.id);
    ElMessage.success("授权名单已保存");
  } catch (error) {
    notifyError(error, "保存授权失败");
  } finally {
    savingGrants.value = false;
  }
}
const grantUserLabel = (user) =>
  user.display_name ? `${user.display_name}（${user.username || `#${user.id}`}）` : (user.username || `#${user.id}`);
const optionsFor = (kind) =>
  kind === "skills"
    ? capabilities.skills.map((s) => ({
        id: s.folder,
        name: s.folder,
        description: "",
      }))
    : capabilities.mcp_servers.map((s) => ({
        id: s.id,
        name: s.name,
        description: s.enabled ? "已启用" : "未启用",
      }));
const selectedResources = (kind) =>
  (kind === "skills" ? form.skill_folders : form.mcp_server_ids).map(
    (id) => optionsFor(kind).find((s) => s.id === id) || { id, name: id },
  );
const availableResources = (kind) => {
  const selected = kind === "skills" ? form.skill_folders : form.mcp_server_ids;
  return optionsFor(kind).filter((item) => !selected.includes(item.id));
};
function addResource(kind, id) {
  if (
    !canManage.value ||
    publishing.value ||
    !availableResources(kind).some((item) => item.id === id)
  )
    return;
  const key = kind === "skills" ? "skill_folders" : "mcp_server_ids";
  form[key] = [...form[key], id];
  activeResourcePicker.value = "";
}
function setMcpTools(id, names) {
  if (names === undefined) delete form.mcp_tool_selection[id];
  else form.mcp_tool_selection = { ...form.mcp_tool_selection, [id]: names };
}
function removeResource(kind, id) {
  if (canManage.value && !publishing.value) {
    const key = kind === "skills" ? "skill_folders" : "mcp_server_ids";
    form[key] = form[key].filter((v) => v !== id);
    if (kind === "mcp") setMcpTools(id, undefined);
  }
}
function captureRecord(record) {
  if (
    ["content.delta", "text.delta", "thinking.delta"].includes(
      record.event_type,
    )
  )
    return;
  if (!records.value.some((r) => r.seq_id === record.seq_id))
    records.value.push(record);
}
function detachPreview(remount = true) {
  previewTopicId.value = "";
  previewRevision.value = 0;
  if (remount) {
    previewPermissionMode.value = "default";
    conversationKey.value++;
  }
  activeTaskId.value = "";
  runStatus.value = "";
  records.value = [];
  previewError.value = "";
}
async function resolvePreviewEndpoint() {
  const generation = loadGeneration;
  if (dirty.value && !(await handleSave(true))) throw new Error('请先保存有效草稿');
  if (dirty.value || generation !== loadGeneration) throw new Error('配置已变化，请重新调试');
  const topic = await dataagentApi.createAgentPreviewTopic(agentId.value, draft.revision);
  if (generation !== loadGeneration) throw new Error('智能体已切换');
  previewTopicId.value = topic.topic_id;
  previewRevision.value = draft.revision;
  return topic.topic_id;
}
function previewTransportFactory(topicId) {
  const revision = previewRevision.value || draft.revision;
  const previewApi = {
    ...api,
    taskApi: {
      ...api.taskApi,
      deliverMessage: (data) =>
        dataagentApi.submitAgentPreview(agentId.value, {
          expected_revision: revision,
          topic_id: topicId,
          message_content: data.content,
          provider_id: data.provider_id,
          model: data.model,
          permission_mode: data.permission_mode,
        }),
      streamSdkEvents: (taskId, options) =>
        api.taskApi.streamSdkEvents(taskId, {
          ...options,
          onRecord: (record) => {
            captureRecord(record);
            options.onRecord(record);
          },
        }),
    },
  };
  const transport = createNl2SqlTransport(previewApi, topicId, {
    getAgentId: () => agentId.value,
  });
  const load = transport.loadConversation;
  transport.loadConversation = async () => {
    const result = await load();
    const latest = [...result.messages]
      .reverse()
      .find((m) => m.role === "assistant");
    (latest?.records || []).forEach(captureRecord);
    return result;
  };
  // Ratings for test conversations have no product meaning.
  delete transport.submitFeedback;
  return transport;
}
async function beforePreviewSend({ attachments = [] } = {}) {
  if (!canManage.value || sending.value || running.value || busy.value) return false;
  const generation = loadGeneration;
  const attachmentRevision = previewTopicId.value ? previewRevision.value : null;
  sending.value = true;
  previewError.value = '';
  try {
    if (dirty.value && !(await handleSave(true))) return false;
    if (dirty.value) throw new Error('保存期间配置发生变化，请重新发送');
    if (generation !== loadGeneration) return false;
    if (attachments.length && attachmentRevision !== draft.revision) {
      detachPreview(false);
      await nextTick();
      throw new Error('草稿已更新，请重新添加附件后发送');
    }
    if (previewTopicId.value && previewRevision.value !== draft.revision) detachPreview(false);
    records.value = [];
    return true;
  } finally {
    sending.value = false;
  }
}
async function sendPreview(text) {
  if (!canManage.value || busy.value || running.value || sending.value || !hasModels.value || !String(text || '').trim()) return;
  await conversationRef.value?.sendMessage(String(text).trim());
}
function onRunChange(event) {
  runStatus.value = event.detail?.status || "";
  activeTaskId.value = event.detail?.taskId || activeTaskId.value;
  if (running.value) {
    draft.preview_status = "running";
  }
}
async function onComplete() {
  if (!canManage.value) return;
  try {
    syncDraft(await dataagentApi.getAgentDraft(agentId.value));
  } catch (error) {
    notifyError(error, "读取调试状态失败");
  }
}
function onConversationError(event) {
  previewError.value = event.detail?.message || "调试失败";
}
async function resetPreview() {
  if (running.value || !previewTopicId.value) return;
  clearing.value = true;
  try {
    await api.topicApi.deleteTopic(previewTopicId.value);
    detachPreview();
    syncDraft(await dataagentApi.getAgentDraft(agentId.value));
  } catch (error) {
    notifyError(error, "清空失败");
  } finally {
    clearing.value = false;
  }
}
function openPublish() {
  if (!canPublish.value) return;
  publishAck.value = false;
  publishDialog.value.showModal();
}
async function handlePublish() {
  if (!canPublish.value || !publishAck.value || publishing.value) return;
  publishing.value = true;
  try {
    const result = await dataagentApi.publishAgent(
      agentId.value,
      draft.revision,
    );
    syncDraft(result);
    publishDialog.value.close();
    ElMessage.success(`已发布 v${result.published_version}`);
  } catch (error) {
    notifyError(error, "发布失败");
  } finally {
    publishing.value = false;
  }
}
const goBack = () =>
  router.push(
    withAgentContext({ name: "IntelligentQueryAgents" }, route.query),
  );
const openChat = () =>
  router.push(
    withAgentContext(
      { path: "/chat", query: { agent_id: form.agent_id } },
      route.query,
    ),
  );
async function confirmLeave() {
  if (!dirty.value && !running.value && !sending.value) return true;
  try {
    await ElMessageBox.confirm(
      running.value || sending.value
        ? "调试仍在运行，离开后可返回查看结果。"
        : "尚有未保存的修改，是否离开？",
      "离开工作台",
      {
        confirmButtonText: "离开",
        cancelButtonText: "继续编辑",
        type: "warning",
      },
    );
    return true;
  } catch {
    return false;
  }
}
onBeforeRouteLeave(confirmLeave);
onBeforeRouteUpdate(async (to) => {
  if (to.params.agentId === route.params.agentId) return true;
  if (!(await confirmLeave())) return false;
  return true;
});
watch(agentId, () => {
  mcpMenuOpen.value = false;
  mcpConfigOpen.value = false;
  detachPreview();
  baseline.value = "";
  loadDetail();
});
watch(dirty, (value) => {
  if (value) {
    publishAck.value = false;
    publishDialog.value?.close();
  }
});
const beforeUnload = (event) => {
  if (dirty.value || running.value || sending.value) {
    event.preventDefault();
    event.returnValue = "";
  }
};
onMounted(() => {
  window.addEventListener("beforeunload", beforeUnload);
  loadDetail();
});
onBeforeUnmount(() => { loadGeneration++; window.removeEventListener("beforeunload", beforeUnload); });
</script>

<style scoped src="./agentWorkbench.css"></style>
<style scoped src="./conversationPresentation.css"></style>
<style scoped>
.agent-workbench {
  min-height: 100%;
}
.sandbox-tools-hint {
  font-size: 12px;
  color: var(--muted);
  margin-bottom: 8px;
}
.sandbox-tools {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  gap: 6px 12px;
}
.sandbox-tool {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}
.sandbox-tool span {
  color: var(--muted);
}
.mcp-popover-trigger {
  flex: none;
  width: 36px;
  height: 36px;
}
.mcp-popover-trigger svg { width: 17px; height: 17px; }
.mcp-popover-trigger[aria-expanded="true"] {
  color: var(--primary-dark);
  background: var(--primary-soft);
}
/* Element Plus also uses the title as the popover's accessible name. */
.head-actions :deep(.agent-actions-popover .el-popover__title) {
  display: none;
}
.mcp-popover {
  display: grid;
  gap: 4px;
}
.mcp-access-control {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-height: 36px;
  padding: 0 8px;
}
.mcp-config-action {
  justify-content: flex-start;
  padding-inline: 8px;
}
.mcp-access-switch {
  width: 34px;
  height: 19px;
  flex: 0 0 auto;
  border: 0;
  border-radius: 10px;
  background: #8292aa;
  padding: 0;
  position: relative;
}
.mcp-access-switch::after {
  content: '';
  position: absolute;
  left: 3px;
  top: 3px;
  width: 13px;
  height: 13px;
  border-radius: 50%;
  background: white;
}
.mcp-access-switch[aria-checked="true"] { background: #2563eb; }
.mcp-access-switch[aria-checked="true"]::after { transform: translateX(15px); }
.mcp-access-switch[aria-disabled="true"] {
  cursor: wait;
  opacity: 0.65;
}
.mcp-access-switch:focus-visible {
  outline: 2px solid #2563eb;
  outline-offset: 2px;
}
.config-scroll {
  border: 0;
  margin: 0;
  min-width: 0;
}
.config-scroll:disabled {
  opacity: 1;
}
.builtin-content {
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font: 11px/1.85 var(--font);
}
.title-row h1 {
  overflow-wrap: anywhere;
}
.mcp-row {
  flex-wrap: wrap;
}
.resource-copy {
  min-width: 0;
}
.resource-copy strong {
  overflow-wrap: anywhere;
}
.resource-add-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
}
.resource-add {
  flex: 1;
  min-width: 0;
}
.resource-add-row > .icon-button {
  flex-shrink: 0;
  color: var(--muted);
}
.load-state {
  min-height: 360px;
  display: flex;
  flex-direction: column;
  gap: 20px;
  align-items: center;
  justify-content: center;
  color: var(--secondary);
}
.preview-reset {
  display: inline-flex;
  gap: 5px;
  width: auto;
  padding: 0 6px;
  flex-shrink: 0;
  font-size: 12px;
  white-space: nowrap;
}
.preview-conversation {
  display: block;
  min-height: 0;
  height: 100%;
  width: 100%;
  --dac-content-max-width: 100%;
  --dac-content-padding-inline: 20px;
  --dac-message-gap: 22px;
  --dac-bg: #fff;
}
.preview-conversation.debug-hidden::part(messages),
.preview-conversation.debug-hidden::part(empty),
.preview-conversation.debug-hidden::part(suggestions) {
  visibility: hidden;
  pointer-events: none;
}
.preview-viewport {
  flex: 1;
  min-height: 0;
  position: relative;
  overflow: hidden;
}
.preview-viewport .debug-content {
  position: absolute;
  inset: 0 0 var(--preview-composer-height, 130px);
}
.preview-viewport .chat-content {
  height: 100%;
}
.preview-conversation::part(root) {
  justify-content: flex-start;
}
.preview-conversation::part(messages) {
  flex: 1;
  overflow: auto;
}
.preview-conversation::part(empty) {
  flex: 1;
  display: block;
}
.preview-conversation::part(messages) {
  padding-top: 19px;
}
.trace-detail pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 220px;
  overflow: auto;
}
.config-scroll :deep(.el-select__wrapper) {
  box-shadow: 0 0 0 1px var(--border) inset;
  min-height: 36px;
}
.grant-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 10px;
  flex-wrap: wrap;
}
.grant-hint {
  font-size: 12px;
  color: #64748b;
}
</style>
