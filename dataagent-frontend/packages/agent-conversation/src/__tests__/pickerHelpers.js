import { nextTick } from 'vue'

/** Open an OptionPicker by its `data-control` and click one option. */
export async function pickOption(root, control, value) {
  const trigger = root.querySelector(`[data-control="${control}"]`)
  if (!trigger) throw new Error(`${control} picker not found`)
  trigger.click()
  await nextTick()
  await nextTick()
  const option = trigger.closest('.dac-option-picker')?.querySelector(`[role="option"][data-value="${value}"]`)
  if (!option) throw new Error(`${control} option ${value} not found`)
  option.click()
  await nextTick()
}

/** The value an OptionPicker currently shows. */
export const pickedValue = (root, control) => root.querySelector(`[data-control="${control}"]`)?.getAttribute('data-value')
