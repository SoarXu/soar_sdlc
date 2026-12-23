<template>
  <svg class="graph-lines" :viewBox="`0 0 ${width} 100`" preserveAspectRatio="none" aria-hidden="true">
    <path v-for="i in graph.through" :key="'t' + i" :d="`M${x(i)} 0V100`" :stroke="color(i)" />
    <path v-for="i in graph.incoming" :key="'i' + i" :d="curve(i, 0)" :stroke="color(i)" />
    <path v-for="i in graph.outgoing" :key="'o' + i" :d="curve(i, 100)" :stroke="color(i)" />
    <path v-if="graph.missing.length" :d="`M${x(graph.lane)} 50v33`" stroke="#8193aa" stroke-dasharray="3 4" />
  </svg>
  <button class="graph-node" type="button" :class="{ merge, unknown: graph.unknown }"
          :style="{ left: x(graph.lane) + 'px', color: color(graph.lane) }"
          :title="label" :aria-label="label" @click="emit('inspect')" />
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({ graph: Object, merge: Boolean, width: Number, sha: String })
const emit = defineEmits(['inspect'])
const colors = ['#1769d2', '#0c907d', '#8855c7', '#c96a27', '#2685a5', '#ac466c']
const color = lane => colors[lane % colors.length]
const x = lane => 18 + lane * 19
function curve(i, edge) {
  const end = x(props.graph.lane)
  return `M${x(i)} ${edge} C${x(i)} 50 ${end} ${edge} ${end} 50`
}
const label = computed(() => {
  const note = props.graph.unknown ? '父提交信息未同步' : props.graph.missing.length ? '部分父提交不在当前记录中' : ''
  return [props.merge ? '合并' : '提交', props.sha, note, '查看 Diff'].filter(Boolean).join(' · ')
})
</script>

<style scoped>
.graph-lines { position: absolute; top: -0.5px; left: 0; width: 100%; height: calc(100% + 1px); pointer-events: none; }
path { vector-effect: non-scaling-stroke; fill: none; stroke-width: 2.2; stroke-linecap: round; }
.graph-node {
  position: absolute; top: 50%; transform: translate(-50%, -50%); display: grid; place-items: center;
  background: transparent; padding: 0; border: 0; width: 24px; height: 24px; cursor: pointer; border-radius: 50%;
}
.graph-node::after {
  content: ''; width: 9px; height: 9px; border-radius: 50%; background: currentColor;
  box-shadow: 0 0 0 2px white;
}
.merge::after { background: white; border: 3px solid currentColor; width: 8px; height: 8px; box-sizing: content-box; }
.unknown::after { background: white; color: #8496ad; border: 2px dotted; }
.graph-node:is(:hover, :focus-visible) { background: #1769d21a; outline: 1px solid currentColor; }
</style>
