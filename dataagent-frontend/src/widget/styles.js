export const WIDGET_STYLES = `
:host([data-odw-widget-mode="inline"]) {
  display: block;
  width: 100%;
  height: 100%;
  min-height: 0;
  container-type: inline-size;
}

[data-odw-widget-mount] {
  height: 100%;
}

/* Slim scrollbars for every scroll surface inside the widget (shadow-DOM scoped). */
* {
  scrollbar-width: thin;
  scrollbar-color: rgba(15, 23, 42, 0.18) transparent;
}

*::-webkit-scrollbar {
  width: 6px;
  height: 6px;
}

*::-webkit-scrollbar-track {
  background: transparent;
}

*::-webkit-scrollbar-thumb {
  background: rgba(15, 23, 42, 0.18);
  border-radius: 999px;
}

*::-webkit-scrollbar-thumb:hover {
  background: rgba(15, 23, 42, 0.32);
}

*::-webkit-scrollbar-corner {
  background: transparent;
}

.odw-widget {
  --odw-assistant-paper: #ffffff;
  --odw-assistant-border: #e6e9ef;
  --odw-assistant-ink: #172033;
  --odw-assistant-accent: #6f49d3;
  --odw-assistant-hover: #f4f2fa;
  --odw-assistant-check: #526cff;
  --odw-assistant-shadow: rgba(15, 23, 42, .14);
  position: fixed;
  z-index: 2147483000;
  font-family: Inter, "PingFang SC", "Microsoft YaHei", Arial, sans-serif;
  color: #172033;
}

.odw-widget.is-bottom-right {
  right: 24px;
  bottom: 24px;
}

.odw-widget.is-bottom-left {
  left: 24px;
  bottom: 24px;
}

.odw-widget.is-inline {
  position: relative;
  z-index: auto;
  inset: auto;
  width: 100%;
  height: 100%;
  min-height: 0;
}

.odw-launcher {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 56px;
  height: 56px;
  padding: 0;
  border: 1px solid var(--odw-assistant-border);
  border-radius: 50%;
  background: var(--odw-assistant-paper);
  box-shadow:
    0 2px 8px rgba(0, 0, 0, 0.14),
    0 8px 28px rgba(0, 0, 0, 0.12);
  cursor: pointer;
  touch-action: none;
  transition: transform 0.18s ease, box-shadow 0.2s ease;
  animation: odw-launcher-entrance 0.35s cubic-bezier(0.34, 1.2, 0.64, 1) both;
}

.odw-launcher:hover {
  transform: translateY(-2px);
  box-shadow:
    0 4px 14px rgba(0, 0, 0, 0.18),
    0 14px 40px rgba(0, 0, 0, 0.14);
}

.odw-launcher:active {
  transform: scale(0.93);
  transition-duration: 0.06s;
}

.odw-launcher__icon {
  width: 28px;
  height: 28px;
  flex-shrink: 0;
  transform-origin: center center;
  transition: transform 0.2s ease;
}

.odw-launcher__icon.is-working,
.odw-launcher.is-working .odw-launcher__icon {
  animation: odw-star-breathe 2s ease-in-out infinite;
}

.odw-panel {
  position: relative;
  width: var(--odw-panel-width, clamp(440px, 30vw, 720px));
  height: min(860px, calc(100vh - 48px));
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border-radius: 14px;
  background: #ffffff;
  box-shadow:
    0 0 0 1px rgba(0, 0, 0, 0.06),
    0 8px 24px rgba(0, 0, 0, 0.08),
    0 24px 64px rgba(0, 0, 0, 0.12);
  animation: odw-panel-entrance 0.24s cubic-bezier(0.22, 1, 0.36, 1) both;
  transition: width 0.3s cubic-bezier(0.2, 0, 0, 1);
}

/* Fixed panels retain the same chat tree; the host reserves space via panel-layout. */
.odw-widget.is-docked-left { inset: 0 auto 0 0; }
.odw-widget.is-docked-right { inset: 0 0 0 auto; }
.odw-widget.is-docked-left .odw-panel,
.odw-widget.is-docked-right .odw-panel {
  width: min(var(--odw-dock-width, 440px), 100vw);
  height: 100vh;
  height: 100dvh;
  border-radius: 0;
  animation: none;
}
.odw-widget.is-docked-left .odw-panel__header,
.odw-widget.is-docked-right .odw-panel__header { border-radius: 0; cursor: default; }
.odw-layout-control { position: relative; }
.odw-layout-menu {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  z-index: 30;
  width: 208px;
  padding: 6px;
  border: 1px solid var(--odw-assistant-border);
  border-radius: 10px;
  background: var(--odw-assistant-paper);
  color: var(--odw-assistant-ink);
  box-shadow: 0 8px 24px var(--odw-assistant-shadow);
}
.odw-layout-menu button {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-height: 44px;
  padding: 0 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 14px;
  text-align: left;
  cursor: pointer;
}
.odw-layout-menu button:active { background: var(--odw-assistant-hover); }
.odw-layout-menu button:disabled { opacity: .55; cursor: not-allowed; }
.odw-layout-menu button:hover { background: var(--odw-assistant-hover); }
.odw-layout-menu button:focus-visible { outline: 2px solid var(--odw-assistant-accent); outline-offset: -2px; }
.odw-layout-menu svg { width: 20px; height: 20px; flex: none; }
.odw-layout-check { margin-left: auto; color: var(--odw-assistant-check); }

.odw-widget.is-dragged {
  right: auto;
  bottom: auto;
}

.odw-widget.is-interacting .odw-panel {
  transition: none;
  user-select: none;
}

.odw-resize-handle {
  position: absolute;
  right: 2px;
  bottom: 2px;
  z-index: 12;
  width: 18px;
  height: 18px;
  display: flex;
  align-items: flex-end;
  justify-content: flex-end;
  padding: 2px;
  color: rgba(23, 32, 51, 0.28);
  cursor: nwse-resize;
  touch-action: none;
}

.odw-resize-handle:hover {
  color: rgba(23, 32, 51, 0.5);
}

.odw-resize-handle svg {
  width: 12px;
  height: 12px;
  display: block;
}

.odw-widget.is-inline .odw-panel {
  width: 100%;
  height: 100%;
  min-height: 420px;
  border: none;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
  animation: none;
}

/* ensure WidgetChat fills remaining panel height */
.odw-panel > :not(.odw-panel__header) {
  flex: 1;
  min-height: 0;
}

.odw-panel__header {
  min-height: 52px;
  padding: 0 8px 0 16px;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  background: var(--odw-widget-color);
  color: #ffffff;
  border-radius: 14px 14px 0 0;
  cursor: move;
  user-select: none;
  touch-action: none;
}

.odw-panel__header .odw-icon-button {
  cursor: pointer;
  touch-action: auto;
}

.odw-widget.is-inline .odw-panel__header {
  display: none;
}

.odw-panel__heading {
  min-width: 0;
  flex: 1;
}

.odw-panel__title {
  font-size: 14px;
  font-weight: 600;
  letter-spacing: 0.1px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.odw-panel__subtitle {
  margin-top: 1px;
  font-size: 11px;
  letter-spacing: 0.1px;
  color: rgba(255, 255, 255, 0.58);
}

.odw-panel__actions {
  display: flex;
  align-items: center;
  gap: 2px;
}

.odw-icon-button {
  flex: 0 0 auto;
  width: 32px;
  height: 32px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: rgba(255, 255, 255, 0.72);
  line-height: 1;
  cursor: pointer;
  transition: background 0.14s ease, color 0.14s ease;
}

.odw-icon-button:not(:disabled):hover {
  background: rgba(255, 255, 255, 0.16);
  color: #ffffff;
}

.odw-icon-button:focus-visible { outline: 2px solid currentColor; outline-offset: -2px; }
.odw-icon-button:active:not(:disabled) { transform: translateY(1px); }

.odw-icon-button:disabled {
  opacity: 0.38;
  cursor: not-allowed;
}

.odw-icon-svg {
  width: 16px;
  height: 16px;
  display: block;
}

.query-workbench {
  --sidebar-bg: #ffffff;
  --sidebar-border: #e5eaf1;
  --sidebar-text: #1f1f1f;
  --sidebar-text-muted: #8c8c8c;
  --surface: #f4f5f7;
  --surface-muted: #f9fafc;
  --surface-soft: #eef1f5;
  --line: #e5eaf1;
  --line-soft: #eff1f5;
  --text: #1f1f1f;
  --text-muted: #595959;
  --text-soft: #a0aabf;
  --accent: var(--odw-widget-color);
  --accent-soft: color-mix(in srgb, var(--odw-widget-color) 10%, #fff);
  --content-max-width: clamp(680px, 82%, 1180px);
  height: 100%;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  border: 1px solid #e5eaf1;
  border-radius: 18px;
  overflow: hidden;
  position: relative;
  background: #fff;
  box-shadow: 0 8px 20px rgba(15, 23, 42, 0.035);
}

.query-workbench.is-history-open {
  grid-template-columns: 220px minmax(0, 1fr);
}

/* Floating mode and narrow inline mode: history panel is an overlay drawer so
   opening/closing it never changes the panel width or squeezes the chat area. */
.query-workbench.is-floating.is-history-open,
.query-workbench.is-inline.is-narrow-inline.is-history-open {
  grid-template-columns: minmax(0, 1fr);
}

.query-workbench.is-floating .query-sidebar,
.query-workbench.is-inline.is-narrow-inline .query-sidebar {
  position: absolute;
  inset: 0 auto 0 0;
  z-index: 12;
  width: min(240px, 80%);
  box-shadow: 16px 0 34px rgba(15, 23, 42, 0.16);
  border-right: 1px solid var(--sidebar-border);
}

.query-workbench.is-floating .query-sidebar-backdrop,
.query-workbench.is-inline.is-narrow-inline .query-sidebar-backdrop {
  display: block;
}

.query-workbench .query-sidebar-backdrop {
  display: none;
}

.query-inline-topbar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  padding: 6px 12px;
  border-bottom: 1px solid var(--line-soft);
  background: #ffffff;
}

.query-inline-history-btn {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 10px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #ffffff;
  color: var(--text);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.14s ease, border-color 0.14s ease, color 0.14s ease;
}

.query-inline-history-btn:hover {
  background: var(--surface-muted);
  border-color: color-mix(in srgb, var(--accent) 45%, var(--line));
  color: var(--accent);
}

.query-inline-history-btn:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 1px;
}

.query-inline-history-icon {
  width: 15px;
  height: 15px;
  flex-shrink: 0;
}

.query-inline-history-btn .odw-badge-dot {
  position: static;
  box-shadow: none;
}

.query-workbench.is-narrow-inline .query-notice-capsule {
  top: 48px;
}

.query-main-head-left {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
  flex: 1;
}

@container (max-width: 600px) {
  .query-workbench.is-history-open {
    grid-template-columns: minmax(0, 1fr);
  }
  .query-workbench .query-sidebar {
    position: absolute;
    inset: 0 auto 0 0;
    z-index: 12;
    width: min(240px, 80%);
    box-shadow: 16px 0 34px rgba(15, 23, 42, 0.16);
    border-right: 1px solid var(--sidebar-border);
  }
  .query-workbench .query-sidebar-backdrop {
    display: block;
  }
}

.query-workbench.is-floating {
  border: none;
  border-radius: 0 0 14px 14px;
  box-shadow: none;
}

.query-sidebar {
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 16px 12px;
  background: var(--sidebar-bg);
  border-right: 1px solid var(--sidebar-border);
  color: var(--sidebar-text);
}

.query-sidebar-backdrop {
  position: absolute;
  inset: 0;
  z-index: 11;
  background: rgba(15, 23, 42, 0.34);
}

.query-sidebar-head {
  display: flex;
  align-items: center;
  padding: 4px 8px 16px;
}

.query-brand {
  font-size: 17px;
  font-weight: 700;
  color: var(--sidebar-text);
}

.query-brand-meta {
  margin-top: 3px;
  font-size: 12px;
  color: var(--text-soft);
}

.query-sidebar-brand {
  font-size: 14px;
  font-weight: 600;
  color: var(--sidebar-text);
}

.query-btn-new {
  width: 100%;
  height: 32px;
  padding: 0 12px;
  border: none;
  border-radius: 6px;
  background: var(--accent);
  color: #fff;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: filter 0.15s ease;
}

.query-btn-new:hover:not(:disabled) {
  filter: brightness(1.1);
}

.query-btn-new:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.query-sidebar-search {
  padding: 0 8px 12px;
}

.query-search-btn {
  width: 100%;
  height: 34px;
  box-sizing: border-box;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 0 11px;
  background: var(--surface-muted);
  color: var(--text-muted, #64748b);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease, color 0.15s ease;
}

.query-search-btn:hover {
  border-color: var(--accent);
  background: #fff;
  color: var(--text);
}

.query-search-icon {
  flex: none;
}

.query-session-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}

.query-session-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.query-session-item {
  width: 100%;
  border: none;
  border-radius: 8px;
  padding: 8px 10px;
  background: transparent;
  text-align: left;
  color: var(--sidebar-text);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.query-session-item:hover:not(:disabled) {
  background: var(--surface-muted);
}

.query-session-item.active {
  background: color-mix(in srgb, var(--accent) 10%, #fff);
}

.query-session-item.is-child {
  padding: 6px 10px 6px 18px;
}

.query-session-indent {
  flex: none;
  font-size: 11px;
  color: #9aa5b4;
}

.query-session-agent-tag {
  flex: none;
  max-width: 96px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 0 5px;
  border-radius: 7px;
  font-size: 10px;
  line-height: 16px;
  background: #e3eafa;
  color: #2f5fc4;
}

.query-child-bar {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 14px;
  border-bottom: 1px solid var(--line-soft);
  background: #f8fafd;
  font-size: 12px;
}

.query-child-badge {
  flex: none;
  padding: 1px 7px;
  border-radius: 8px;
  background: #e3eafa;
  color: #2f5fc4;
}

.query-child-back-btn {
  border: none;
  background: transparent;
  padding: 0;
  color: #2f5fc4;
  font: inherit;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.query-child-back-btn:hover { text-decoration: underline; }

.query-session-item:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.query-session-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 400;
}

.query-session-meta {
  flex-shrink: 0;
  color: var(--sidebar-text-muted);
  font-size: 11px;
}

.query-session-dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  margin-right: 5px;
  vertical-align: middle;
}

.query-session-dot.is-error {
  background: #F56C6C;
}

.query-session-dot.is-suspended {
  background: #A0AABF;
}

.query-empty-sessions {
  padding: 18px 12px;
  color: var(--text-soft);
  font-size: 13px;
}

.query-session-loading {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.query-session-spinner {
  width: 14px;
  height: 14px;
  color: var(--accent);
  animation: query-spin 1s linear infinite;
}

.query-session-spinner-track {
  stroke: rgba(0, 0, 0, 0.05);
}

.query-session-spinner-head {
  stroke: currentColor;
}

@keyframes query-spin {
  to { transform: rotate(360deg); }
}

.query-main {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: #fff;
  position: relative;
}

.query-login-required {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  box-sizing: border-box;
  padding: 32px 24px;
  text-align: center;
}

.query-login-required-icon {
  width: 38px;
  height: 38px;
  margin-bottom: 18px;
  color: var(--accent);
}

.query-login-required-title {
  color: var(--text);
  font-size: 18px;
  font-weight: 700;
  line-height: 1.4;
}

.query-login-required-text {
  margin-top: 8px;
  color: var(--text-muted);
  font-size: 13px;
  line-height: 1.6;
}

.query-login-required-action {
  min-width: 104px;
  margin-top: 22px;
  padding: 9px 18px;
  border: 1px solid var(--accent);
  border-radius: 6px;
  background: var(--accent);
  color: #fff;
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
  text-decoration: none;
  cursor: pointer;
}

.query-login-required-action:hover {
  filter: brightness(0.94);
}

.query-error-card {
  display: inline-flex;
  gap: 8px;
  align-items: flex-start;
  padding: 10px 14px;
  border: 1px solid #fecaca;
  border-radius: 12px;
  color: #b91c1c;
  background: #fff7f7;
  font-size: 13px;
}

.query-error-banner {
  flex: none;
  margin: 10px 14px 0;
}

.query-error-label {
  font-weight: 700;
}

.widget-conversation {
  flex: 1;
  min-height: 0;
  display: block;
  width: 100%;
  --dac-primary: var(--odw-widget-color, #4A90A4);
  --dac-primary-dark: color-mix(in srgb, var(--odw-widget-color, #4A90A4) 78%, #000);
  --dac-primary-hover: color-mix(in srgb, var(--odw-widget-color, #4A90A4) 85%, #000);
  --dac-accent: var(--odw-widget-color, #4A90A4);
  --dac-user-bubble-bg: var(--odw-widget-color, #4A90A4);
  --dac-user-bubble-color: #ffffff;
  --dac-user-bubble-radius: 16px 16px 4px 16px;
  --dac-font-family: Inter, "PingFang SC", "Microsoft YaHei", Arial, sans-serif;
  --dac-content-max-width: var(--content-max-width);
  --dac-content-padding-inline: 20px;
  --dac-content-padding-block: 16px;
  --dac-message-gap: 16px;
  --dac-picker-max-width: 220px;
}

.query-workbench.is-floating .widget-conversation {
  --dac-content-padding-inline: 14px;
  --dac-content-padding-block: 12px;
  --dac-message-gap: 14px;
}

.widget-conversation::part(messages) {
  scrollbar-width: thin;
}

.widget-conversation::part(suggestions) {
  margin-bottom: 18px;
  gap: 8px;
}

.query-workbench.is-floating .widget-conversation::part(suggestion) {
  padding: 4px 12px;
  font-size: 11px;
}

.query-sdk-empty {
  text-align: center;
  padding: 16px 8px 6px;
}

.query-config-empty {
  margin: 0 auto 14px;
  text-align: center;
  color: var(--text-muted);
}

.query-config-empty-title {
  color: var(--text);
  font-size: 16px;
  font-weight: 700;
}

.query-config-empty-text {
  margin-top: 6px;
  color: var(--text-muted);
  font-size: 13px;
}

.query-landing-greeting {
  font-size: 24px;
  font-weight: 700;
  color: #162131;
  margin-bottom: 12px;
  text-align: center;
}

.query-landing-agent-name {
  color: var(--accent);
}

.query-workbench.is-floating .query-landing-greeting {
  font-size: 20px;
  margin-bottom: 10px;
}

.query-landing-suggestions-title {
  text-align: center;
  color: #64748b;
  font-size: 13px;
  margin: 0;
}

@keyframes odw-launcher-entrance {
  from { opacity: 0; transform: scale(0.6); }
  to   { opacity: 1; transform: scale(1); }
}

@keyframes odw-panel-entrance {
  from { opacity: 0; transform: translateY(14px) scale(0.98); }
  to   { opacity: 1; transform: translateY(0) scale(1); }
}

@media (prefers-reduced-motion: reduce) {
  .odw-launcher, .odw-panel { animation: none; transition: none; }
  .odw-launcher:hover, .odw-launcher:active, .odw-icon-button:active:not(:disabled) { transform: none; }
}

@media (max-width: 520px) {
  .odw-widget.is-bottom-right:not(.is-docked-left):not(.is-docked-right),
  .odw-widget.is-bottom-left:not(.is-docked-left):not(.is-docked-right) {
    right: 12px;
    bottom: 12px;
    left: 12px;
  }

  .odw-panel {
    width: calc(100vw - 24px);
    height: min(620px, calc(100vh - 24px));
  }
}

@media (max-width: 720px) {
  .odw-widget.is-inline .odw-panel {
    min-height: 360px;
  }
}

/* ── Background Task & Multi-session Notifications ──────────────────────── */
.odw-launcher-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.odw-launcher__badge {
  position: absolute;
  top: 2px;
  right: 2px;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #059669;
  border: 1.5px solid #ffffff;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.15);
  z-index: 2;
  animation: odw-badge-pop 0.3s cubic-bezier(0.175, 0.885, 0.32, 1.275);
}

.odw-launcher__working {
  /* Scheme 1: Background task indicator is rendered via smooth twin-star breathing
     on the inner icon (.is-working), leaving the white launcher button clean without
     an intrusive blue dot. The element remains in the DOM for accessibility and tests. */
  position: absolute;
  width: 0;
  height: 0;
  opacity: 0;
  pointer-events: none;
  overflow: hidden;
}

.odw-launcher-bubble {
  position: absolute;
  bottom: calc(100% + 12px);
  right: 0;
  width: 260px;
  padding: 10px 12px;
  background: #ffffff;
  border-radius: 12px;
  box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.16), 0 8px 10px -6px rgba(0, 0, 0, 0.08);
  border: 1px solid #e2e8f0;
  display: flex;
  align-items: flex-start;
  gap: 10px;
  cursor: pointer;
  z-index: 1000;
  text-align: left;
  transition: transform 0.15s ease, box-shadow 0.15s ease;
}

.odw-launcher-bubble:hover {
  transform: translateY(-2px);
  box-shadow: 0 14px 28px -4px rgba(0, 0, 0, 0.2);
}

.odw-launcher-bubble__icon {
  font-size: 18px;
  line-height: 1.2;
  flex-shrink: 0;
}

.odw-launcher-bubble__content {
  flex: 1;
  min-width: 0;
}

.odw-launcher-bubble__title {
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  line-height: 1.3;
}

.odw-launcher-bubble__desc {
  font-size: 12px;
  color: #64748b;
  margin-top: 2px;
  line-height: 1.3;
}

.odw-launcher-bubble__close {
  background: transparent;
  border: none;
  color: #94a3b8;
  font-size: 16px;
  cursor: pointer;
  padding: 0 2px;
  line-height: 1;
}

.odw-launcher-bubble__close:hover {
  color: #475569;
}

.odw-panel__actions .odw-history-toggle {
  position: relative;
}

.odw-badge-dot {
  position: absolute;
  top: 4px;
  right: 4px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.odw-badge-dot.is-completed {
  background: #059669;
  box-shadow: 0 0 0 1.5px var(--odw-widget-color, #4A90A4);
  animation: odw-badge-pop 0.3s cubic-bezier(0.175, 0.885, 0.32, 1.275);
}

.odw-badge-dot.is-working {
  background: #60a5fa;
  box-shadow: 0 0 0 1.5px var(--odw-widget-color, #4A90A4);
  animation: odw-pulse 1.8s infinite;
}

.query-notice-capsule {
  position: absolute;
  top: 8px;
  left: 10px;
  right: 10px;
  z-index: 60;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  background: rgba(255, 255, 255, 0.98);
  backdrop-filter: blur(8px);
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  box-shadow: 0 8px 20px -4px rgba(15, 23, 42, 0.12), 0 2px 6px -1px rgba(15, 23, 42, 0.06);
  font-size: 13px;
  color: #1e293b;
}

.query-notice-capsule.is-success,
.query-notice-capsule.is-awaiting,
.query-notice-capsule.is-permission,
.query-notice-capsule.is-error {
  border: 1px solid #e2e8f0;
}

.query-notice-icon {
  font-size: 15px;
  flex-shrink: 0;
}

.query-notice-info {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.query-notice-title {
  font-weight: 600;
  color: #0f172a;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 140px;
}

.query-notice-desc {
  color: #64748b;
  font-size: 12px;
  white-space: nowrap;
}

.query-notice-action {
  flex-shrink: 0;
  padding: 4px 10px;
  background: var(--odw-widget-color, #4A90A4);
  color: #ffffff;
  border: none;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: opacity 0.15s;
}

.query-notice-action:hover {
  opacity: 0.9;
}

.query-notice-close {
  flex-shrink: 0;
  background: transparent;
  border: none;
  color: #94a3b8;
  font-size: 16px;
  cursor: pointer;
  padding: 0 4px;
  line-height: 1;
}

.query-notice-close:hover {
  color: #475569;
}

.query-session-item-main {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.query-session-tag {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.4;
  flex-shrink: 0;
}

.query-session-tag.is-completed {
  background: #ecfdf5;
  color: #059669;
  border: 1px solid #a7f3d0;
}

.query-session-tag.is-awaiting {
  background: #fffbeb;
  color: #d97706;
  border: 1px solid #fde68a;
}

.query-session-tag.is-permission {
  background: #eff6ff;
  color: #2563eb;
  border: 1px solid #bfdbfe;
}

.odw-capsule-anim-enter-active,
.odw-capsule-anim-leave-active {
  transition: all 0.28s cubic-bezier(0.16, 1, 0.3, 1);
}

.odw-capsule-anim-enter-from,
.odw-capsule-anim-leave-to {
  opacity: 0;
  transform: translateY(-12px);
}

.odw-bubble-fade-enter-active,
.odw-bubble-fade-leave-active {
  transition: all 0.25s cubic-bezier(0.16, 1, 0.3, 1);
}

.odw-bubble-fade-enter-from,
.odw-bubble-fade-leave-to {
  opacity: 0;
  transform: translateY(8px);
}

@keyframes odw-badge-pop {
  0% { transform: scale(0); opacity: 0; }
  70% { transform: scale(1.2); }
  100% { transform: scale(1); opacity: 1; }
}

@keyframes odw-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

@keyframes odw-star-breathe {
  0%, 100% {
    transform: scale(0.88);
    opacity: 0.85;
    filter: drop-shadow(0 0 0 rgba(163, 110, 255, 0));
  }
  50% {
    transform: scale(1.18);
    opacity: 1;
    filter: drop-shadow(0 2px 8px rgba(163, 110, 255, 0.45));
  }
}

@media (prefers-reduced-motion: reduce) {
  .odw-launcher__icon.is-working,
  .odw-launcher.is-working .odw-launcher__icon {
    animation: none;
    opacity: 0.9;
  }
}

/* Backup Scheme 3 (Rotating streamer ring):
   Can be activated by adding .has-streamer to .odw-launcher if the outer ring is desired.
.odw-launcher.has-streamer::before {
  content: '';
  position: absolute;
  inset: -3.5px;
  border-radius: 50%;
  background: conic-gradient(from 0deg, transparent 0%, transparent 40%, #ED63ED 68%, #A36EFF 85%, #526CFF 100%);
  animation: odw-spin-streamer 1.6s linear infinite;
  z-index: -1;
}
@keyframes odw-spin-streamer {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}
*/

`
