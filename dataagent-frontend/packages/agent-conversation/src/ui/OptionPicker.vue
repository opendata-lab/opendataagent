<template>
  <div ref="root" class="dac-option-picker" :part="`${kind}-picker`" :style="{ '--dac-option-menu-space': menuSpace }">
    <!-- Closed: an icon and the chosen option's short name, no box. The model
         and permission pickers share this one component so they look and
         behave the same. -->
    <button ref="trigger" type="button" class="dac-option-trigger" :data-control="control" :part="`${kind}-select`"
      role="combobox" :aria-label="ariaLabel" aria-haspopup="listbox" :aria-expanded="open"
      :aria-controls="listId" :disabled="disabled" :title="selected?.desc || selected?.label || ariaLabel"
      :data-value="modelValue"
      @click="toggle" @keydown="onKeydown">
      <span class="dac-option-icon" aria-hidden="true"><slot name="icon" :selected="selected" /></span>
      <span class="dac-option-label">{{ selected?.name || selected?.label || placeholder }}</span>
      <svg class="dac-option-caret" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="12" height="12" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
    </button>
    <ul v-if="open" :id="listId" class="dac-option-menu" :class="`is-${align}`" role="listbox" :aria-label="listLabel || ariaLabel">
      <li v-for="(option, index) in options" :key="option.value">
        <button type="button" role="option" :data-value="option.value"
          :aria-selected="option.value === modelValue" :class="{ 'is-active': index === activeIndex }"
          @mouseenter="activeIndex = index" @click="choose(option.value)" @keydown="onKeydown">
          <span class="dac-option-text">
            <span class="dac-option-name">{{ option.label }}</span>
            <span v-if="option.desc" class="dac-option-desc">{{ option.desc }}</span>
          </span>
          <span v-if="option.value === modelValue" class="dac-option-check" aria-hidden="true">✓</span>
        </button>
      </li>
    </ul>
  </div>
</template>
<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
const props = defineProps({
  modelValue: String,
  /** `{ value, label, name?, desc? }`; `name` is the short form shown when closed. */
  options: { type: Array, default: () => [] },
  disabled: Boolean,
  /** Names the control for hosts and tests (`data-control`) and its parts. */
  kind: { type: String, required: true },
  control: { type: String, required: true },
  ariaLabel: { type: String, required: true },
  listLabel: { type: String, default: '' },
  placeholder: { type: String, default: '' },
  /** Which edge of the trigger the menu lines up with. */
  align: { type: String, default: 'start' },
})
const emit = defineEmits(['update:modelValue'])
const root = ref(null), trigger = ref(null), open = ref(false), activeIndex = ref(0)
const menuSpace = ref('300px')
const listId = `dac-option-${useId()}`
const selected = computed(() => props.options.find(item => item.value === props.modelValue))
function close() { open.value = false }
function toggle() {
  if (props.disabled || !props.options.length) return
  if (open.value) return close()
  const card = root.value?.closest('.dac-input-card')
  if (card) {
    const own = root.value.getBoundingClientRect()
    const box = card.getBoundingClientRect()
    const room = props.align === 'end' ? own.right - box.left - 10 : box.right - own.left - 10
    menuSpace.value = `${Math.max(own.width, room)}px`
  }
  activeIndex.value = Math.max(0, props.options.findIndex(item => item.value === props.modelValue))
  open.value = true
}
function choose(value) {
  if (props.disabled) return
  emit('update:modelValue', value)
  close()
  trigger.value?.focus()
}
async function focusOption() {
  await nextTick()
  root.value?.querySelectorAll('[role="option"]')[activeIndex.value]?.focus()
}
function onKeydown(event) {
  if (props.disabled || !props.options.length) return
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); trigger.value?.focus(); return }
  if (event.key === 'Tab') { close(); return }
  if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
    event.preventDefault()
    if (!open.value) toggle()
    else if (event.key === 'Home') activeIndex.value = 0
    else if (event.key === 'End') activeIndex.value = props.options.length - 1
    else activeIndex.value = (activeIndex.value + (event.key === 'ArrowDown' ? 1 : -1) + props.options.length) % props.options.length
    focusOption()
  } else if (open.value && ['Enter', ' '].includes(event.key)) {
    event.preventDefault()
    choose(props.options[activeIndex.value]?.value)
  }
}
function onOutside(event) { if (!event.composedPath().includes(root.value)) close() }
watch(() => props.disabled, value => { if (value) close() })
onMounted(() => { document.addEventListener('pointerdown', onOutside); window.addEventListener('resize', close) })
onBeforeUnmount(() => { document.removeEventListener('pointerdown', onOutside); window.removeEventListener('resize', close) })
</script>
<style>
.dac-option-picker { position: relative; flex: 0 1 auto; min-width: 0; max-width: 180px; }
.dac-option-trigger { display: flex; align-items: center; gap: 5px; max-width: 100%; border: 0; border-radius: 6px; padding: 5px 7px; background: transparent; color: var(--dac-text-muted, #64748b); font-family: inherit; font-size: 12px; line-height: 1.5; cursor: pointer; }
.dac-option-trigger:hover:not(:disabled), .dac-option-trigger[aria-expanded="true"] { background: var(--dac-thinking-hover-bg, #f1f5f9); color: var(--dac-text-color, #334155); }
.dac-option-trigger:disabled { opacity: .5; cursor: not-allowed; }
.dac-option-trigger:focus-visible, .dac-option-menu button:focus-visible { outline: 2px solid var(--dac-primary, #3b82f6); outline-offset: 2px; }
.dac-option-icon { display: inline-flex; flex: none; align-items: center; }
.dac-option-icon:empty { display: none; }
.dac-option-label { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.dac-option-caret { flex: none; opacity: .7; }
.dac-option-menu { position: absolute; bottom: calc(100% + 8px); z-index: 20; width: max-content; min-width: 200px; max-width: min(320px, var(--dac-picker-max-width, 320px), var(--dac-option-menu-space, 320px)); max-height: 280px; overflow: auto; margin: 0; padding: 4px; list-style: none; border: 1px solid #e2e8f0; border-radius: 8px; background: #fff; box-shadow: 0 8px 24px rgb(15 23 42 / 12%); }
.dac-option-menu.is-start { left: 0; }
.dac-option-menu.is-end { right: 0; }
.dac-option-menu button { display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%; padding: 7px 10px; border: 0; border-radius: 5px; background: transparent; color: #334155; font: inherit; font-size: 12px; text-align: left; overflow-wrap: anywhere; cursor: pointer; }
.dac-option-menu button.is-active { background: #f1f5f9; }
.dac-option-menu button[aria-selected="true"] .dac-option-name, .dac-option-check { color: var(--dac-primary, #3b82f6); }
.dac-option-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.dac-option-desc { color: var(--dac-text-muted, #64748b); font-size: 11px; }
</style>
