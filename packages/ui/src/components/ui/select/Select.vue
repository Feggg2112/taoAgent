<script setup lang="ts">
/** 下拉选择根组件，基于 Reka UI SelectRoot。 */
import {
  SelectRoot,
  useForwardPropsEmits,
  type SelectRootEmits,
  type SelectRootProps,
} from 'reka-ui'

const props = defineProps<SelectRootProps>()
const emits = defineEmits<SelectRootEmits>()
const forwarded = useForwardPropsEmits(props, emits)
</script>

<template>
  <SelectRoot data-slot="select" v-bind="forwarded">
    <slot />
  </SelectRoot>
</template>
