<template>
  <el-form :model="modelValue" label-position="top" class="entry-fields">
    <el-form-item label="标题" required :error="errors.title">
      <el-input v-model="modelValue.title" maxlength="40" show-word-limit placeholder="一句话说明这条知识" />
    </el-form-item>
    <el-form-item label="适用场景" required :error="errors.when_text">
      <el-input v-model="modelValue.when_text" maxlength="120" show-word-limit placeholder="什么情况下应该用到它" />
      <div class="hint">助手根据标题与适用场景判断是否需要读取全文。</div>
    </el-form-item>
    <el-form-item label="内容" required :error="errors.body">
      <el-input
        v-model="modelValue.body"
        type="textarea"
        :rows="bodyLimit > 1200 ? 12 : 6"
        :maxlength="bodyLimit"
        show-word-limit
        placeholder="具体做法、业务口径或参考文档，支持粘贴长文。不要写具体数值或客户名。"
      />
    </el-form-item>
    <div class="field-row">
      <el-form-item label="业务域" :error="errors.domain">
        <el-input v-model="modelValue.domain" maxlength="64" show-word-limit placeholder="如：交易、调度（选填）" />
      </el-form-item>
      <el-form-item label="业务对象" :error="errors.canonical_subject">
        <el-input v-model="modelValue.canonical_subject" maxlength="80" show-word-limit placeholder="如：订单、GMV（选填）" />
      </el-form-item>
    </div>
    <el-form-item label="作用于" required :error="errors.target">
      <el-select v-model="modelValue.target" style="width: 100%" filterable>
        <el-option label="全局（所有助手）" value="global" />
        <el-option v-for="agent in agents" :key="agent.agent_id" :value="agent.agent_id" :label="agent.name" />
      </el-select>
    </el-form-item>
  </el-form>
</template>
<script setup>
import { computed, reactive, ref, watch } from 'vue'

const props = defineProps({
  modelValue: { type: Object, required: true },
  agents: { type: Array, default: () => [] },
  source: { type: String, default: 'manual' }
})

const bodyLimit = computed(() => (props.source === 'digest' ? 1200 : 20000))
const errors = reactive({})
const submitted = ref(false)

function validate() {
  submitted.value = true
  for (const [field, limit] of Object.entries({ title: 40, when_text: 120, body: bodyLimit.value, target: Infinity })) {
    const value = String(props.modelValue[field] || '').trim()
    errors[field] = !value ? '请填写此项' : Array.from(value).length > limit ? `最多 ${limit} 字` : ''
  }
  for (const [field, limit] of Object.entries({ domain: 64, canonical_subject: 80 })) {
    const value = String(props.modelValue[field] || '').trim()
    errors[field] = value && Array.from(value).length > limit ? `最多 ${limit} 字` : ''
  }
  return Object.values(errors).every(error => !error)
}

watch(() => [props.modelValue, bodyLimit.value], () => { if (submitted.value) validate() }, { deep: true })
defineExpose({ validate, bodyLimit })
</script>
<style scoped>
.hint { color: #64748b; font-size: 12px; line-height: 1.5; margin-top: 5px; }
.field-row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
@media (max-width: 640px) { .field-row { grid-template-columns: 1fr; } }
</style>
