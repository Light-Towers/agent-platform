<!-- ============================================================================
 * AttachmentChips.vue — 消息附件回显（单一实现，历史与本轮共用，P3）
 * image kind：缩略图走 AuthImage（带 Bearer 取 /chat/image/<ref>）；file kind：文件 chip。
 * 无附件时不渲染。无 <style> 块，形状落 base.css。
 * ==========================================================================-->
<script setup lang="ts">
import AuthImage from './AuthImage.vue'

/** 与 sessions.ts 的 ChatAttachment 同形；历史气泡与本轮共用。 */
interface AttachmentShape {
  kind: string
  ref: string
  name?: string
  mime?: string
}

defineProps<{ attachments: readonly AttachmentShape[] | null | undefined }>()
</script>

<template>
  <div
    v-if="attachments && attachments.length > 0"
    class="attach-list"
  >
    <span
      v-for="(a, i) in attachments"
      :key="a.ref || i"
      class="attach-chip"
    >
      <AuthImage
        v-if="a.kind === 'image'"
        :url="'/chat/image/' + a.ref"
        :alt="a.name || '图片'"
        img-class="attach-thumb"
      />
      <span
        v-else
        class="attach-file-ico"
        aria-hidden="true"
      >📄</span>
      <span
        v-if="a.kind !== 'image'"
        class="attach-name"
      >{{ a.name || '文件' }}</span>
    </span>
  </div>
</template>
