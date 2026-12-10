<!-- 质量与发布工作台：统一入口，不承载业务写操作。 -->
<script setup lang="ts">
import { RouterLink } from 'vue-router'
</script>

<template>
  <section class="quality-workbench">
    <div class="ry-card">
      <h2>质量与发布工作台</h2>
      <p class="hint">
        评估记录、质量治理、发布管理属于同一条质量链路：先看证据，再做准入，最后执行发布。
      </p>
    </div>

    <div class="quality-workbench__grid">
      <RouterLink
        to="/evaluations"
        class="ry-card quality-workbench__card"
      >
        <h3>评估记录</h3>
        <p>查看 Run、Score、Metric、Baseline、Compare 与 Evidence Status。</p>
        <span class="ry-btn">查看证据</span>
      </RouterLink>

      <RouterLink
        to="/quality"
        class="ry-card quality-workbench__card"
      >
        <h3>质量治理</h3>
        <p>查看 Release Gate、Approval、Scorecard、风险接受与环境对比。</p>
        <span class="ry-btn">查看准入</span>
      </RouterLink>

      <RouterLink
        to="/releases"
        class="ry-card quality-workbench__card"
      >
        <h3>发布管理</h3>
        <p>查看 Release Artifact、Validate、Authorize、部署、回滚与审计。</p>
        <span class="ry-btn">查看发布</span>
      </RouterLink>
    </div>

    <div class="ry-card">
      <h3>后续能力</h3>
      <p class="hint">
        线上质量反馈（P4）已完成方案设计，尚未实施；当前工作台不包含线上 Incident、反馈与 Dataset Candidate 页面。
      </p>
    </div>
  </section>
</template>
