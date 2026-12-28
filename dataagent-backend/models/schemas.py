"""
Pydantic 数据模型
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CreateTopicRequest(BaseModel):
    title: Optional[str] = None
    agent_id: Optional[str] = None
    permission_mode: Optional[str] = None


class UpdateTopicRequest(BaseModel):
    title: Optional[str] = None
    permission_mode: Optional[str] = None


class DeliverMessageRequest(BaseModel):
    topic_id: str
    content: str
    agent_id: Optional[str] = None
    provider_id: Optional[str] = None
    model: Optional[str] = None
    permission_mode: Optional[str] = None
    target_agent_id: Optional[str] = None
    quoted_topic_id: Optional[str] = None


class PermissionDecisionRequest(BaseModel):
    request_id: str
    decision: str  # "allow" | "deny"
    note: Optional[str] = None
    remember: Optional[Literal["session"]] = None


class PermissionDecisionResponse(BaseModel):
    task_id: str
    request_id: str
    decision: str


class QuestionAnswerRequest(BaseModel):
    request_id: str
    answers: List[Dict[str, Any]] = Field(default_factory=list)


class QuestionAnswerResponse(BaseModel):
    task_id: str
    request_id: str
    accepted: bool


class MessageQueueQueryRequest(BaseModel):
    topic_id: Optional[str] = None
    page: int = 1
    page_size: int = 50


class MessageQueueUpsertRequest(BaseModel):
    topic_id: str
    message_type: str
    message_content: Any


class MessageScheduleQueryRequest(BaseModel):
    topic_id: Optional[str] = None
    page: int = 1
    page_size: int = 50


class MessageScheduleUpsertRequest(BaseModel):
    topic_id: str
    name: str
    message_type: str = "text"
    message_content: Any
    cron_expr: str
    enabled: bool = True
    timezone: Optional[str] = None
    run_mode: Literal["current_topic", "new_topic"] = "current_topic"


class MessageScheduleLogsQueryRequest(BaseModel):
    page: int = 1
    page_size: int = 50


class MessageScheduleRecentLogsQueryRequest(BaseModel):
    schedule_id: Optional[str] = None
    page: int = 1
    page_size: int = 50


class ProviderSettingsUpdate(BaseModel):
    provider_id: str
    api_format: Optional[str] = None
    name: Optional[str] = None
    display_name: Optional[str] = None
    provider_group: Optional[str] = None
    enabled: Optional[bool] = None
    provider_enabled: Optional[bool] = None
    enabled_models: List[str] = Field(default_factory=list)
    custom_models: List[str] = Field(default_factory=list)
    api_key: Optional[str] = None
    auth_token: Optional[str] = None
    base_url: Optional[str] = None
    model_detections: Optional[Dict[str, "ModelDetectionState"]] = None
    models: Optional[List[Any]] = None


class ModelDetectionState(BaseModel):
    status: str = "unverified"
    message: str = ""
    checked_at: str = ""


class ProviderConfig(BaseModel):
    provider_id: str
    api_format: str = "/v1/messages"
    name: str = ""
    display_name: str
    provider_group: str = ""
    base_url: str = ""
    api_key_set: bool = False
    auth_token_set: bool = False
    models: List[Any] = Field(default_factory=list)
    enabled_models: List[str] = Field(default_factory=list)
    supported_models: List[str] = Field(default_factory=list)
    custom_models: List[str] = Field(default_factory=list)
    default_model: str = ""
    enabled: bool = False
    provider_enabled: bool = False
    validation_status: str = "unverified"
    validation_message: str = ""
    model_detections: Dict[str, ModelDetectionState] = Field(default_factory=dict)


class ProviderCreateRequest(ProviderSettingsUpdate):
    pass


class ProviderUpdateRequest(BaseModel):
    api_format: Optional[str] = None
    name: Optional[str] = None
    display_name: Optional[str] = None
    provider_group: Optional[str] = None
    enabled: Optional[bool] = None
    provider_enabled: Optional[bool] = None
    enabled_models: Optional[List[str]] = None
    custom_models: Optional[List[str]] = None
    api_key: Optional[str] = None
    auth_token: Optional[str] = None
    base_url: Optional[str] = None
    model_detections: Optional[Dict[str, "ModelDetectionState"]] = None
    models: Optional[List[Any]] = None


class ProviderListResponse(BaseModel):
    providers: List[ProviderConfig] = Field(default_factory=list)


class McpServerConfig(BaseModel):
    server_id: str
    name: str
    source: str
    transport: str
    url: str = ""
    headers: Dict[str, str] = Field(default_factory=dict)
    command: str = ""
    args: List[str] = Field(default_factory=list)
    env: Dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    deferred: bool = False
    tool_count: int = 0
    description: str = ""
    # Non-admin readers get key names with empty values, so presence has to be
    # reported separately for the UI to show "已配置" without the secret.
    headers_set: bool = False
    env_set: bool = False


class McpServerCreateRequest(BaseModel):
    server_id: Optional[str] = None
    name: str
    transport: str
    url: str = ""
    headers: Dict[str, str] = Field(default_factory=dict)
    command: str = ""
    args: List[str] = Field(default_factory=list)
    env: Dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    deferred: bool = False
    tool_count: int = 0
    description: str = ""


class McpServerUpdateRequest(BaseModel):
    name: Optional[str] = None
    transport: Optional[str] = None
    url: Optional[str] = None
    headers: Optional[Dict[str, str]] = None
    command: Optional[str] = None
    args: Optional[List[str]] = None
    env: Optional[Dict[str, str]] = None
    enabled: Optional[bool] = None
    deferred: Optional[bool] = None
    tool_count: Optional[int] = None
    description: Optional[str] = None


class McpServerListResponse(BaseModel):
    configured: List[McpServerConfig] = Field(default_factory=list)


class McpDetectedTool(BaseModel):
    name: str
    title: str
    description: str = ""
    annotations: Dict[Literal["readOnlyHint", "destructiveHint"], bool] = Field(default_factory=dict)


class McpServerDetectionResponse(BaseModel):
    server_id: str
    status: str
    message: str
    tool_count: int = 0
    tool_names: List[str] = Field(default_factory=list)
    tools: List[McpDetectedTool] = Field(default_factory=list)
    latency_ms: int = 0
    checked_at: str


class ModelDetectionRequest(BaseModel):
    provider_id: str
    model: str
    api_key: Optional[str] = None
    auth_token: Optional[str] = None
    base_url: Optional[str] = None


class ModelDetectionResponse(BaseModel):
    provider_id: str
    model: str
    status: str
    message: str
    checked_at: str


class RuntimeProviderConfig(BaseModel):
    provider_id: str
    api_format: str = "/v1/messages"
    display_name: str
    provider_group: str = ""
    models: List[str] = Field(default_factory=list)
    # Configured context window per model id; models without one are absent.
    context_windows: Dict[str, int] = Field(default_factory=dict)
    default_model: str = ""
    enabled: bool = False
    provider_enabled: bool = False
    validation_status: str = "unverified"
    validation_message: str = ""


class RuntimeConfigResponse(BaseModel):
    default_provider_id: str = ""
    default_model: str = ""
    providers: List[RuntimeProviderConfig] = Field(default_factory=list)
    # Context window assumed for models without a configured one.
    default_context_window: int = 0
    timezone: str = "Asia/Shanghai"


class WidgetAllowedSite(BaseModel):
    website_id: str = ""
    allowed_origins: List[str] = Field(default_factory=list)


class AdminSettingsResponse(BaseModel):
    provider_id: str
    model: str
    providers: List[ProviderConfig] = Field(default_factory=list)
    widget_allowed_sites: List[WidgetAllowedSite] = Field(default_factory=list)
    skills_output_dir: str = ""
    skills_root_dir: str = ""
    updated_at: str = ""


class AdminSettingsUpdateRequest(BaseModel):
    provider_id: Optional[str] = None
    model: Optional[str] = None
    skills_output_dir: Optional[str] = None
    providers: Optional[List[ProviderSettingsUpdate]] = None
    widget_allowed_sites: Optional[List[WidgetAllowedSite]] = None


class SkillDocumentVersionSummary(BaseModel):
    id: int
    document_id: int
    version_no: int
    change_source: str
    change_summary: str = ""
    actor: str = ""
    content_hash: str = ""
    file_size: int = 0
    metadata: Optional[Dict[str, Any]] = None
    parent_version_id: Optional[int] = None
    created_at: str = ""
    is_current: bool = False


class SkillDocumentSummary(BaseModel):
    id: int
    folder: str = ""
    # What the skill is for, from its SKILL.md front matter. Its absence here is
    # why the list showed last_change_summary instead — a reindex note reading
    # "发现磁盘文件" on every row, which looked like a description and was not.
    description: str = ""
    relative_path: str
    file_name: str
    category: str
    content_type: str
    source: str = "bundled"
    current_hash: str = ""
    current_version_id: Optional[int] = None
    version_count: int = 0
    last_change_source: str = ""
    last_change_summary: str = ""
    created_at: str = ""
    updated_at: str = ""
    editable: bool = True
    enabled: bool = False


class SkillDocumentDetail(SkillDocumentSummary):
    current_content: str = ""
    versions: List[SkillDocumentVersionSummary] = Field(default_factory=list)


class SkillDocumentUpdateRequest(BaseModel):
    content: str
    change_summary: Optional[str] = None


class SkillRuntimeUpdateRequest(BaseModel):
    enabled: bool = True


class SkillRuntimeConfig(BaseModel):
    skill_id: str
    enabled: bool = False


class SkillImportResponse(BaseModel):
    skill_id: str
    source: str = "managed"
    enabled: bool = False
    replaced: bool = False
    version: str = ""
    previous_version: str = ""
    imported_documents: List[SkillDocumentSummary] = Field(default_factory=list)
    document_count: int = 0


class SkillUninstallResponse(BaseModel):
    skill_id: str
    removed_documents: List[SkillDocumentSummary] = Field(default_factory=list)
    was_enabled: bool = False
    document_count: int = 0


class SkillDocumentCompareRequest(BaseModel):
    left_version_id: Optional[int] = None
    right_version_id: Optional[int] = None


class SkillDocumentCompareResponse(BaseModel):
    document_id: int
    left_label: str
    right_label: str
    left_content: str = ""
    right_content: str = ""
    diff_text: str = ""
    added_lines: int = 0
    removed_lines: int = 0
    changed_lines: int = 0


class AgentSummary(BaseModel):
    agent_id: str
    name: str
    description: str = ""
    is_default: bool = False
    is_builtin: bool = False


class AgentCatalogProfile(AgentSummary):
    """Anonymous-safe profile used by Chat and Widget agent selectors."""

    preset_questions: List[str] = Field(default_factory=list)


class AgentProfileBase(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    system_prompt: Optional[str] = None
    sandbox_tools: Optional[List[str]] = None
    mcp_server_ids: Optional[List[str]] = None
    mcp_tool_selection: Optional[Dict[str, List[str]]] = None
    skill_folders: Optional[List[str]] = None
    max_turns: Optional[int] = None
    plan_timeout_action: Optional[Literal["park", "approve"]] = None
    env_vars: Optional[Dict[str, str]] = None
    visibility: Optional[Dict[str, Any]] = None
    preset_questions: Optional[List[str]] = None


class AgentProfileCreateRequest(AgentProfileBase):
    name: str


class AgentProfileUpdateRequest(AgentProfileBase):
    expected_revision: int = Field(ge=1)


class AgentDraftRevisionRequest(BaseModel):
    expected_revision: int = Field(ge=1)


class AgentRemoteMcpRequest(BaseModel):
    enabled: bool


class AgentPreviewMessageRequest(AgentDraftRevisionRequest):
    topic_id: str
    message_content: str = Field(min_length=1)
    provider_id: Optional[str] = None
    model: Optional[str] = None
    permission_mode: Optional[str] = None


class AgentSkillCapability(BaseModel):
    folder: str
    source: str = "bundled"
    enabled: bool = False


class AgentMcpServerCapability(BaseModel):
    id: str
    name: str
    enabled: bool = False
    tool_names: List[str] = Field(default_factory=list)


class AgentCapabilitiesResponse(BaseModel):
    mcp_servers: List[AgentMcpServerCapability] = Field(default_factory=list)
    skills: List[AgentSkillCapability] = Field(default_factory=list)


class AgentReadableProfile(BaseModel):
    """Authenticated read-only profile. Environment variables stay admin-only;
    the visibility allow-list is admin-only too — non-admin readers only get
    the ``visibility_mode`` summary."""

    agent_id: str
    name: str
    description: str = ""
    system_prompt: str = ""
    mcp_server_ids: List[str] = Field(default_factory=list)
    skill_folders: List[str] = Field(default_factory=list)
    max_turns: int = 0
    plan_timeout_action: str = "park"
    visibility_mode: str = "all"
    remote_mcp_path: str = ""
    preset_questions: List[str] = Field(default_factory=list)
    is_default: bool = False
    is_builtin: bool = False
    created_at: str = ""
    updated_at: str = ""


class AgentSlashCommandsResponse(BaseModel):
    # Authoritative slash-command names for an agent. ``source`` is "sdk" when the
    # list came from a real run's system/init message, or "fallback" when derived
    # from the agent's enabled skill folders before any run reported it.
    slash_commands: List[str] = Field(default_factory=list)
    source: str = ""


class WorkspaceFile(BaseModel):
    name: str
    rel_path: str
    size: int = 0
    modified_at: str = ""
    content_type: str = "application/octet-stream"
    kind: str = "output"


class WorkspaceFileListResponse(BaseModel):
    files: List[WorkspaceFile] = Field(default_factory=list)


class TopicMessage(BaseModel):
    message_id: str
    topic_id: str
    task_id: Optional[str] = None
    sender_type: str
    type: str
    status: str = "success"
    content: str = ""
    seq_id: int = 0
    usage: Optional[Dict[str, Any]] = None
    blocks: Optional[List[Dict[str, Any]]] = None
    # The records `blocks` were projected from. Clients replay these through the
    # same reducer the live stream uses; `blocks` stays until every client has
    # switched, so the change can be reverted without touching stored data.
    records: Optional[List[Dict[str, Any]]] = None
    resume_after_seq: int = 0
    show_in_ui: bool = True
    quoted_topic_id: Optional[str] = None
    feedback: str = ""
    # Files this message's run generated in the topic workspace (per-run diff),
    # so the chat surface can offer direct downloads on the message itself.
    attachments: List[WorkspaceFile] = Field(default_factory=list)
    error: Optional[Dict[str, Any]] = None
    created_at: str = ""
    updated_at: str = ""
    finished_at: Optional[str] = None


class TopicSummary(BaseModel):
    topic_id: str
    title: str
    agent_id: str = ""
    parent_topic_id: Optional[str] = None
    source: str = "web"
    user_id: Optional[int] = None
    username: str = ""
    display_name: str = ""
    agent: Optional[AgentSummary] = None
    permission_mode: str = "default"
    current_task_id: Optional[str] = None
    current_task_status: Optional[str] = None
    message_count: int = 0
    last_message_preview: str = ""
    created_at: str = ""
    updated_at: str = ""


class TopicDetail(BaseModel):
    topic_id: str
    title: str
    agent_id: str = ""
    parent_topic_id: Optional[str] = None
    source: str = "web"
    user_id: Optional[int] = None
    username: str = ""
    display_name: str = ""
    agent: Optional[AgentSummary] = None
    permission_mode: str = "default"
    current_task_id: Optional[str] = None
    current_task_status: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""


class TopicMessagePageResponse(BaseModel):
    topic_id: str
    page: int = 1
    page_size: int = 200
    order: str = "asc"
    total: int = 0
    items: List[TopicMessage] = Field(default_factory=list)


class TopicSearchSnippet(BaseModel):
    text: str = ""
    highlights: List[List[int]] = Field(default_factory=list)


class TopicSearchItem(BaseModel):
    topic_id: str
    title: str = ""
    title_highlights: List[List[int]] = Field(default_factory=list)
    updated_at: str = ""
    match_kind: Literal["title", "content"]
    message_id: Optional[str] = None
    sender_type: Optional[Literal["user", "assistant"]] = None
    snippet: Optional[TopicSearchSnippet] = None


class TopicSearchResponse(BaseModel):
    items: List[TopicSearchItem] = Field(default_factory=list)
    next_cursor: Optional[str] = None
    has_more: bool = False


class TopicShareSummary(BaseModel):
    share_id: str
    source_topic_id: str
    owner_user_id: int
    owner_display_name: str = ""
    agent_id: str = ""
    agent_name: str = ""
    title: str = ""
    created_at: str = ""


class TopicShareLookupResponse(BaseModel):
    share: Optional[TopicShareSummary] = None


class TopicShareDetail(TopicShareSummary):
    messages: List[Dict[str, Any]] = Field(default_factory=list)
    files: List[WorkspaceFile] = Field(default_factory=list)
    can_fork: bool = False
    cannot_fork_reason: Optional[str] = None
    can_revoke: bool = False


class AdminWidgetTopicSummary(TopicSummary):
    """Administrator history row with ownership and caller-specific access."""

    website_id: str = ""
    external_user_id: str = ""
    visitor_id: str = ""
    auth_user_id: str = ""
    auth_display_name: str = ""
    can_continue: bool = False


class AdminWidgetTopicPage(BaseModel):
    items: List[AdminWidgetTopicSummary] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20


class AdminFeedbackItem(BaseModel):
    """One rated answer in the admin 用户反馈 menu."""

    message_id: str
    topic_id: str
    task_id: Optional[str] = None
    agent_id: str = ""
    feedback: str
    feedback_at: str = ""
    question: str = ""
    answer: str = ""
    topic_title: str = ""
    source: str = "web"          # 'web' links to /chat; 'widget' is shown inline only
    website_id: Optional[str] = None
    user_id: Optional[int] = None
    legacy_user_id: Optional[str] = None
    user_display_name: Optional[str] = None


class AdminFeedbackPage(BaseModel):
    items: List[AdminFeedbackItem] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20
    likes: int = 0               # in the agent/time range, regardless of the rating filter
    dislikes: int = 0


class ExperienceSource(BaseModel):
    task_id: str
    topic_id: str
    agent_id: str = ""
    source: str = "web"          # 'web' can be opened in /chat; 'widget' cannot
    question: str = ""           # shown for Widget sources, which cannot be opened
    answer: str = ""


class ExperienceTargetSummary(BaseModel):
    experience_id: str
    title: str
    when_text: str
    body: str
    scope: Literal["agent", "global"]
    agent_id: Optional[str] = None
    status: Literal["pending", "active", "disabled"]
    domain: Optional[str] = None
    canonical_subject: Optional[str] = None
    claim_key: Optional[str] = None
    entry_type: Optional[str] = None
    subtype: Optional[str] = None
    meta: Optional[Dict[str, Any]] = None
    updated_at: str = ""


class ExperienceVersion(BaseModel):
    """One snapshot of a live knowledge entry (知识修改历史)."""

    version_no: int
    source: str  # baseline | created | approved | edited | proposal_applied | disabled | enabled | restored
    source_ref: Optional[str] = None  # proposal experience_id, or the restored version_no
    updated_by: str = ""
    created_at: Optional[str] = None
    title: str
    when_text: str
    body: str
    status: str
    scope: str
    agent_id: Optional[str] = None
    domain: Optional[str] = None
    canonical_subject: Optional[str] = None
    claim_key: Optional[str] = None
    entry_type: Optional[str] = None
    subtype: Optional[str] = None
    meta: dict[str, Any] = Field(default_factory=dict)


class Experience(BaseModel):
    experience_id: str
    title: str
    when_text: str
    body: str
    scope: Literal["agent", "global"]
    agent_id: Optional[str] = None
    domain: Optional[str] = None
    canonical_subject: Optional[str] = None
    claim_key: Optional[str] = None
    entry_type: Optional[str] = None
    subtype: Optional[str] = None
    operation: Literal["add", "update", "deprecate"] = "add"
    target_experience_id: Optional[str] = None
    target_item: Optional[ExperienceTargetSummary] = None
    dedup_key: Optional[str] = None
    meta: Optional[Dict[str, Any]] = None
    verified_by: Optional[str] = None
    targets: List[str] = Field(default_factory=list)
    review_decision: Optional[Literal["applied", "retired", "rejected"]] = None
    reviewed_at: Optional[str] = None
    source: Literal["manual", "digest"] = "manual"
    source_task_ids: List[str] = Field(default_factory=list)
    sources: List[ExperienceSource] = Field(default_factory=list)
    digest_topic_id: Optional[str] = None
    status: Literal["pending", "active", "disabled"]
    user_id: Optional[int] = None
    updated_by: str = ""
    created_at: str = ""
    updated_at: str = ""


class ExperiencePage(BaseModel):
    items: List[Experience] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20
    digest_enabled: bool = False
    injection_enabled: bool = False
    digest_agent_id: str = ""


class ExperienceCreateRequest(BaseModel):
    scope: Literal["agent", "global"] = "global"
    agent_id: Optional[str] = None
    title: str = Field(min_length=1, max_length=40)
    when_text: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=20000)
    domain: Optional[str] = Field(default=None, max_length=64)
    canonical_subject: Optional[str] = Field(default=None, max_length=80)
    claim_key: Optional[str] = Field(default=None, max_length=80)
    entry_type: Optional[Literal["procedure", "troubleshooting", "fact", "business", "pitfall", "preference"]] = None
    subtype: Optional[str] = Field(default=None, max_length=32)
    meta: Optional[Dict[str, Any]] = None


class ExperienceUpdateRequest(BaseModel):
    status: Optional[Literal["pending", "active", "disabled"]] = None
    scope: Optional[Literal["agent", "global"]] = None
    agent_id: Optional[str] = None
    title: Optional[str] = Field(default=None, min_length=1, max_length=40)
    when_text: Optional[str] = Field(default=None, min_length=1, max_length=120)
    body: Optional[str] = Field(default=None, min_length=1, max_length=20000)
    domain: Optional[str] = Field(default=None, max_length=64)
    canonical_subject: Optional[str] = Field(default=None, max_length=80)
    claim_key: Optional[str] = Field(default=None, max_length=80)
    entry_type: Optional[Literal["procedure", "troubleshooting", "fact", "business", "pitfall", "preference"]] = None
    subtype: Optional[str] = Field(default=None, max_length=32)
    meta: Optional[Dict[str, Any]] = None
    review_decision: Optional[Literal["applied", "retired", "rejected"]] = None


class DigestRunCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    day: Optional[str] = Field(default=None, description="业务日 YYYY-MM-DD（不可晚于今天）")
    agent_id: Optional[str] = Field(default=None, description="仅按日总结时可选，省略表示全部助手")
    topic_ids: Optional[List[str]] = Field(default=None, description="指定会话 ID 列表")

    @model_validator(mode="after")
    def _validate_selector(self) -> "DigestRunCreateRequest":
        has_day = self.day is not None
        has_topics = self.topic_ids is not None
        if has_day == has_topics:
            raise ValueError("request must provide exactly one of {day, agent_id?} or {topic_ids}")
        if has_topics:
            if self.agent_id is not None:
                raise ValueError("agent_id cannot be combined with topic_ids")
            seen: set[str] = set()
            normalized: list[str] = []
            for raw in self.topic_ids or []:
                tid = str(raw or "").strip()
                if tid and tid not in seen:
                    seen.add(tid)
                    normalized.append(tid)
            if not normalized:
                raise ValueError("topic_ids must contain at least one topic_id")
            self.topic_ids = normalized
        else:
            raw_day = str(self.day or "").strip()
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_day):
                raise ValueError("day must be formatted as YYYY-MM-DD")
            try:
                parsed = date.fromisoformat(raw_day)
            except ValueError as exc:
                raise ValueError("invalid calendar day") from exc
            from core.time_utils import get_business_tz

            if parsed > datetime.now(get_business_tz()).date():
                raise ValueError("day cannot be in the future")
            self.day = raw_day
            if self.agent_id is not None:
                cleaned = self.agent_id.strip()
                self.agent_id = cleaned or None
        return self


class DigestRunAcceptedItem(BaseModel):
    agent_id: str
    topic_id: str
    task_id: str
    source_task_count: int


class DigestRunSkippedItem(BaseModel):
    agent_id: Optional[str] = None
    topic_id: Optional[str] = None
    reason: Literal["no_eligible_tasks", "not_found", "digest_topic", "enqueue_failed"]


class DigestRunCreateResponse(BaseModel):
    runs: List[DigestRunAcceptedItem] = Field(default_factory=list)
    skipped: List[DigestRunSkippedItem] = Field(default_factory=list)
    digest_agent_id: str = ""


class UpdateMessageFeedbackRequest(BaseModel):
    feedback: str = ""


class TaskSubmissionResponse(BaseModel):
    accepted: bool = True
    topic_id: str
    task_id: str
    task_status: str
    user_message_id: str
    assistant_message_id: str


class TaskStatusResponse(BaseModel):
    task_id: str
    topic_id: str
    agent_id: str = ""
    agent: Optional[AgentSummary] = None
    task_status: str
    prompt: str = ""
    provider_id: str = ""
    model: str = ""
    cancel_requested_at: Optional[str] = None
    started_at: Optional[str] = None
    heartbeat_at: Optional[str] = None
    finished_at: Optional[str] = None
    error: Optional[Dict[str, Any]] = None
    created_at: str = ""
    updated_at: str = ""


class CancelTaskResponse(BaseModel):
    task_id: str
    task_status: str
    cancel_requested_at: Optional[str] = None
    finished_at: Optional[str] = None


class MessageQueueRecord(BaseModel):
    queue_id: str
    topic_id: str
    agent_id: str = ""
    agent: Optional[AgentSummary] = None
    message_type: str
    message_content: Any = None
    status: str
    last_task_id: Optional[str] = None
    error_message: Optional[str] = None
    source_schedule_id: Optional[str] = None
    source_schedule_log_id: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""


class MessageQueuePageResponse(BaseModel):
    page: int = 1
    page_size: int = 50
    total: int = 0
    list: List[MessageQueueRecord] = Field(default_factory=list)


class MessageScheduleRecord(BaseModel):
    schedule_id: str
    topic_id: str
    topic_title: str = ""
    agent_id: str = ""
    agent: Optional[AgentSummary] = None
    name: str
    message_type: str
    message_content: Any = None
    cron_expr: str
    enabled: bool = True
    timezone: str = "Asia/Shanghai"
    run_mode: str = "current_topic"
    last_task_id: Optional[str] = None
    last_queue_id: Optional[str] = None
    last_run_at: Optional[str] = None
    last_run_status: Optional[str] = None
    last_run_topic_id: Optional[str] = None
    next_run_at: Optional[str] = None
    last_error_message: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""


class MessageSchedulePageResponse(BaseModel):
    page: int = 1
    page_size: int = 50
    total: int = 0
    list: List[MessageScheduleRecord] = Field(default_factory=list)


class MessageScheduleLogRecord(BaseModel):
    schedule_log_id: str
    schedule_id: str
    schedule_name: str = ""
    run_mode: str = "current_topic"
    topic_id: Optional[str] = None
    topic_title: str = ""
    agent_id: str = ""
    agent: Optional[AgentSummary] = None
    queue_id: Optional[str] = None
    task_id: Optional[str] = None
    status: str
    error_message: Optional[str] = None
    is_read: bool = False
    read_at: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    created_at: str = ""


class MessageScheduleLogPageResponse(BaseModel):
    schedule_id: str
    page: int = 1
    page_size: int = 50
    total: int = 0
    list: List[MessageScheduleLogRecord] = Field(default_factory=list)


class MessageScheduleRecentLogsResponse(BaseModel):
    page: int = 1
    page_size: int = 50
    total: int = 0
    unread_count: int = 0
    list: List[MessageScheduleLogRecord] = Field(default_factory=list)


class SdkEventRecord(BaseModel):
    seq_id: int
    turn_index: int = 0
    record_type: str
    event_type: Optional[str] = None
    data: Dict[str, Any] = Field(default_factory=dict)
    created_at: Optional[str] = None


class SdkEventPageResponse(BaseModel):
    task_id: str
    task_status: str
    after_id: int
    next_after_id: int
    has_more: bool
    records: List[SdkEventRecord] = Field(default_factory=list)


class WidgetEventItem(BaseModel):
    event_type: str
    agent_id: Optional[str] = None
    topic_id: Optional[str] = None
    task_id: Optional[str] = None
    message_id: Optional[str] = None
    payload: Optional[Dict[str, Any]] = None
    client_ts: Optional[str] = None


class WidgetEventBatchRequest(BaseModel):
    events: List[WidgetEventItem] = Field(default_factory=list)


class WidgetEventIngestResponse(BaseModel):
    accepted: int = 0


# ---- Evaluation ----

class EvalDatasetSummary(BaseModel):
    dataset_id: str
    name: str
    description: str = ""
    category: str = ""
    suite_tags: Any = Field(default_factory=list)
    case_count: int = 0
    dataset_hash: str = ""
    status: str = "active"
    user_id: Optional[int] = None
    created_by: str = ""
    created_at: Any = None
    updated_at: Any = None


class EvalDatasetCreateRequest(BaseModel):
    name: str
    description: str = ""
    category: str = ""
    suite_tags: List[str] = Field(default_factory=list)


class EvalDatasetUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    suite_tags: Optional[List[str]] = None
    status: Optional[str] = None


class EvalCaseSummary(BaseModel):
    id: int = 0
    dataset_id: str = ""
    case_id: str = ""
    case_type: str = ""
    category: str = ""
    suite_tags: Any = Field(default_factory=list)
    question: str = ""
    updated_at: Any = None


class EvalCaseDetail(BaseModel):
    id: int = 0
    dataset_id: str = ""
    case_id: str = ""
    case_type: str = ""
    category: str = ""
    suite_tags: Any = Field(default_factory=list)
    question: str = ""
    turns: Any = None
    case_json: Any = None
    updated_at: Any = None


class EvalCaseUpsertRequest(BaseModel):
    case_json: Dict[str, Any]


class EvalImportResponse(BaseModel):
    dataset_id: str
    name: str
    case_count: int = 0
    dataset_hash: str = ""
    errors: List[str] = Field(default_factory=list)


class EvalRunSummary(BaseModel):
    run_id: str
    dataset_id: str = ""
    dataset_hash: str = ""
    run_label: str = ""
    environment_label: str = ""
    evaluation_engine: str = ""
    engine_version: str = ""
    model: str = ""
    judge_model: str = ""
    run_status: str = ""
    passed: bool = False
    recommendation: str = ""
    total_cases: int = 0
    passed_cases: int = 0
    failed_cases: int = 0
    average_score: float = 0.0
    started_at: Any = None
    ingested_at: Any = None


class EvalRunDetail(BaseModel):
    run_id: str
    dataset_id: str = ""
    dataset_hash: str = ""
    run_label: str = ""
    environment_label: str = ""
    evaluation_engine: str = ""
    engine_version: str = ""
    model: str = ""
    judge_model: str = ""
    judge_prompt_version: str = ""
    metric_semantics_version: str = ""
    concurrency: int = 1
    run_status: str = ""
    passed: bool = False
    recommendation: str = ""
    total_cases: int = 0
    passed_cases: int = 0
    failed_cases: int = 0
    veto_count: int = 0
    judge_failed_count: int = 0
    average_score: float = 0.0
    metrics_json: Any = None
    summary_json: Any = None
    started_at: Any = None
    ingested_at: Any = None


class EvalRunIngestRequest(BaseModel):
    run_id: Optional[str] = None
    started_at: Optional[str] = None
    summary: Dict[str, Any]
    cases: List[Dict[str, Any]] = Field(default_factory=list)


class EvalRunCaseSummary(BaseModel):
    id: int = 0
    run_id: str = ""
    case_id: str = ""
    category: str = ""
    score: float = 0.0
    case_passed: bool = False
    task_status: str = ""
    hallucination: bool = False
    dimension_scores_json: Any = None
    failure_attribution: List[str] = []
    judge_comment: str = ""


class EvalRunCaseDetail(BaseModel):
    id: int = 0
    run_id: str = ""
    case_id: str = ""
    category: str = ""
    score: float = 0.0
    case_passed: bool = False
    task_status: str = ""
    hallucination: bool = False
    dimension_scores_json: Any = None
    case_json: Any = None


class EvalTrendPoint(BaseModel):
    run_id: str = ""
    run_label: str = ""
    evaluation_engine: str = ""
    model: str = ""
    average_score: float = 0.0
    passed: bool = False
    total_cases: int = 0
    passed_cases: int = 0
    failed_cases: int = 0
    intent_accuracy: Optional[float] = None
    ontology_accuracy: Optional[float] = None
    relation_accuracy: Optional[float] = None
    hallucination_rate: float = 0.0
    result_consistency_rate: Optional[float] = None
    data_accuracy: Optional[float] = None
    effective_pass_rate: Optional[float] = None
    completion_rate: Optional[float] = None
    time_accuracy: Optional[float] = None
    answer_accuracy: Optional[float] = None
    tool_sql_accuracy: Optional[float] = None
    avg_e2e_seconds: Optional[float] = None
    p90_e2e_seconds: Optional[float] = None
    avg_execution_seconds: Optional[float] = None
    avg_judge_seconds: Optional[float] = None
    avg_agent_turns: Optional[float] = None
    avg_user_turns: Optional[float] = None
    avg_tool_calls: Optional[float] = None
    avg_sql_executions: Optional[float] = None
    avg_input_tokens: Optional[float] = None
    avg_output_tokens: Optional[float] = None
    avg_cache_tokens: Optional[float] = None
    time: str = ""
    started_at: Any = None
    ingested_at: Any = None
