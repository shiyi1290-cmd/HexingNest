/**
 * Pure constants and shell markup template for the Sheets & Exports page.
 * No DOM access or network side effects at import time.
 */

import {icon} from '../icons.js';

export const VALID_TABS = new Set(['presets', 'exports', 'engine']);

export function buildSheetsShell() {
  return `
    <div class="page">
      <div class="page-head">
        <div class="page-head-title">
          <h1>板材库 · 导出台账 · 引擎队列</h1>
          <p>管理常用板材规格与单价，追溯带 SHA-256 校验的生产图纸，监控本机 HiGHS 求解队列。</p>
        </div>
        <div class="page-head-acts" id="sheets-head-acts"></div>
      </div>

      <nav class="subtab-bar" role="tablist" aria-label="板材与导出子模块">
        <button type="button" class="subtab" role="tab" data-stab="presets">${icon('sheets', 15)}<span>板材与材质单价库</span></button>
        <button type="button" class="subtab" role="tab" data-stab="exports">${icon('download', 15)}<span>生产图纸导出台账</span></button>
        <button type="button" class="subtab" role="tab" data-stab="engine">${icon('cpu', 15)}<span>求解队列与引擎状态</span></button>
      </nav>

      <!-- Tab 1: Sheet & Material Price Library -->
      <section data-panel="presets">
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>板材预设名称</th>
                <th>材质 / 板厚</th>
                <th class="num-col">幅面尺寸 (mm)</th>
                <th class="num-col">边距 / 件距</th>
                <th class="num-col">单价 (¥/m²)</th>
                <th>孔内套料</th>
                <th style="text-align:right">操作</th>
              </tr>
            </thead>
            <tbody id="presets-tbody"></tbody>
          </table>
        </div>
      </section>

      <!-- Tab 2: Production Drawing Export Ledger -->
      <section data-panel="exports" hidden style="display:flex;flex-direction:column;gap:12px">
        <div class="format-guide">
          <div class="format-chip"><strong>DXF (R2010)</strong><span>激光/CNC 切割直边轮廓与内孔（纯矢量）</span></div>
          <div class="format-chip"><strong>PDF (1:1 mm)</strong><span>按真实物理毫米尺寸分板分页打印与拼版</span></div>
          <div class="format-chip"><strong>SVG (1:1 mm)</strong><span>矢量轮廓与内嵌高清图，便于核图与二次编辑</span></div>
          <div class="format-chip"><strong>CSV 清单</strong><span>逐件坐标、旋转角与未排原因 BOM 明细表</span></div>
          <div class="format-chip"><strong>NEST / ZIP</strong><span>含原图资产的离线工程包与 SHA-256 清单</span></div>
        </div>
        <div class="panel">
          <div class="panel-head">
            <h2>${icon('file', 15)}<span>导出归档记录</span></h2>
            <div class="toolbar-inline">
              <select id="exp-proj-filter" class="select sm" style="width:220px"></select>
              <button type="button" class="btn sm" id="exp-refresh">${icon('refresh', 13)}<span>刷新</span></button>
            </div>
          </div>
          <div class="table-wrap" style="border:none;border-radius:0 0 var(--radius-md) var(--radius-md)">
            <table class="data-table">
              <thead>
                <tr>
                  <th>导出时间</th>
                  <th>所属工程</th>
                  <th>格式</th>
                  <th>文件名</th>
                  <th class="num-col">大小</th>
                  <th>SHA-256 摘要</th>
                  <th style="text-align:right">下载</th>
                </tr>
              </thead>
              <tbody id="exports-tbody"></tbody>
            </table>
          </div>
        </div>
      </section>

      <!-- Tab 3: Solver Queue, Engine Health & Collapsible Audit -->
      <section data-panel="engine" hidden style="display:flex;flex-direction:column;gap:14px">
        <div id="engine-alerts"></div>
        <div class="health-grid" id="health-grid"></div>

        <div class="panel">
          <div class="panel-head">
            <h2>${icon('cpu', 15)}<span>求解队列与任务历史</span></h2>
            <button type="button" class="btn sm" id="jobs-refresh">${icon('refresh', 13)}<span>刷新队列</span></button>
          </div>
          <div class="table-wrap" style="border:none;border-radius:0 0 var(--radius-md) var(--radius-md)">
            <table class="data-table">
              <thead>
                <tr>
                  <th>状态</th>
                  <th>所属工程</th>
                  <th>方案标签</th>
                  <th>求解阶段 / 进度</th>
                  <th class="num-col">耗时</th>
                  <th>创建时间</th>
                  <th style="text-align:right">操作</th>
                </tr>
              </thead>
              <tbody id="jobs-tbody"></tbody>
            </table>
          </div>
        </div>

        <details class="audit-details" id="audit-details">
          <summary class="audit-summary">
            <span style="display:inline-flex;align-items:center;gap:7px">${icon('audit', 15)}<span>操作审计日志（点击展开）</span></span>
            ${icon('chevronDown', 14)}
          </summary>
          <div class="audit-body">
            <div class="toolbar-inline" style="justify-content:space-between">
              <div class="search-box" style="width:260px">
                ${icon('search', 13)}
                <input type="search" id="audit-search" class="input sm" placeholder="按动作、对象或详情检索…">
              </div>
              <button type="button" class="btn sm" id="audit-refresh">${icon('refresh', 13)}<span>刷新日志</span></button>
            </div>
            <div class="table-wrap">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>操作者</th>
                    <th>动作</th>
                    <th>对象</th>
                    <th>详情</th>
                  </tr>
                </thead>
                <tbody id="audit-tbody"></tbody>
              </table>
            </div>
          </div>
        </details>
      </section>
    </div>`;
}
