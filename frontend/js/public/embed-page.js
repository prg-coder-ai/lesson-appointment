/* 右侧内容区 iframe 嵌入（2026-12-08）
 * 为什么要有这个文件：
 *   租户端 admin.html 的「课堂监控 / 审计日志 / 我的推广」、平台端 platform_admin.html 的
 *   「审计日志 / 我的推广」、师生端 student/teacher.html 的「我的推广」原先都是
 *   window.location.href 跳独立页，主框架右侧内容区随即留白，用户丢失左侧菜单上下文。
 *   现改为 iframe 内嵌到 dynamic-content-center，与 2026-11-04 legal.html「协议与政策」
 *   的做法保持一致；切菜单时调用方清空内容区，iframe 随之卸载。
 * 独立页不删：URL 带 embed=1 时它们只隐藏自己的 header，直接访问旧书签/深链仍是完整页面。
 * 四端内容区变量名不同（teacher.html 叫 dynamicContent），所以容器由调用方显式传入，
 * 本文件不按固定 id 找 DOM，避免把某一端的结构假设卖给其他三端。 */
(function () {
  'use strict';

  /**
   * 把独立页嵌进主框架的右侧内容区。
   * @param {HTMLElement} container 右侧内容区元素（各端变量名不同，故由调用方传入）
   * @param {string} page 独立页文件名，如 'promo.html'
   * @param {Object} [params] 额外查询参数，如 { from: 'platform_admin.html' }
   * @param {string} [title] iframe 无障碍标题
   */
  function embedPageInCenter(container, page, params, title) {
    if (!container || !page) return;

    var base = (typeof window.pageUrl === 'function') ? window.pageUrl(page) : page;
    var query = [];
    if (params && typeof params === 'object') {
      Object.keys(params).forEach(function (k) {
        if (params[k] !== null && typeof params[k] !== 'undefined') {
          query.push(encodeURIComponent(k) + '=' + encodeURIComponent(params[k]));
        }
      });
    }
    // embed=1 放最后：被嵌页面据此隐藏自身 header，避免右侧区域出现双层导航。
    query.push('embed=1');
    var url = base + (base.indexOf('?') >= 0 ? '&' : '?') + query.join('&');

    // 高度口径与 legal_view 一致；min-height 保证内容区在矮屏上仍可滚动阅读。
    container.innerHTML =
      '<div class="card" style="padding:0;overflow:hidden;">' +
        '<iframe src="' + url + '" title="' + (title || page) + '" ' +
        'style="display:block;width:100%;height:calc(100vh - 150px);min-height:420px;border:0;background:#fff;">' +
        '</iframe>' +
      '</div>';
  }

  window.embedPageInCenter = embedPageInCenter;
})();
