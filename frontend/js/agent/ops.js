/* 智能客服运营台（2026-12-24 WP6）
 * 并入现有管理端：admin.html 菜单 data-module="agent" → embedPageInCenter('agent-ops.html')。
 * 全部端点从 shared/apiPaths.js 经桥接取得（window.ApiPaths.ENDPOINTS），
 * 状态文案与质检指标从 shared/domain/agent.js 经桥接取得（window.AgentDomain），
 * 鉴权沿用 utility_request.js 的 Bearer token 与 AuthzRules 声明式授权。
 * 前端铁律：顶层 IIFE；onclick 一律 window.*；同文件禁同名函数。
 */
(function () {
  'use strict';

  var EP = (window.ApiPaths && window.ApiPaths.ENDPOINTS) || {};
  var AD = window.AgentDomain || {};
  var _ticketAction = null;
  var _bindingAction = null;
  var _conversations = [];
  var _tickets = [];
  var _channels = [];
  var _toastTimer = null;

  function esc(v) {
    if (v === null || v === undefined) return '';
    return String(v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function val(id) {
    var el = document.getElementById(id);
    return el ? String(el.value || '').trim() : '';
  }
  function setVal(id, v) {
    var el = document.getElementById(id);
    if (el) el.value = (v === null || v === undefined) ? '' : String(v);
  }
  function numOrNull(s) {
    if (!s) return null;
    var n = Number(s);
    return isNaN(n) ? null : n;
  }
  function toast(msg) {
    var el = document.getElementById('ao-toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(_toastTimer);
    _toastTimer = setTimeout(function () { el.classList.remove('show'); }, 3200);
  }
  function apiCall(method, url, data) {
    if (!url || typeof window.request !== 'function') {
      return Promise.reject(new Error('端点常量或请求封装未加载'));
    }
    var cfg = { url: url, method: method, customLoading: false, customErrorMsg: false };
    if (data !== undefined && data !== null) cfg.data = data;
    return window.request(cfg);
  }
  function tagOf(text, tone) {
    return '<span class="tag ' + (tone || 'mute') + '">' + esc(text) + '</span>';
  }
  function toneOfStatus(status) {
    if (status === 'sent' || status === 'closed' || status === 'auto') return 'ok';
    if (status === 'pending' || status === 'processing' || status === 'degraded') return 'warn';
    if (status === 'failed' || status === 'skipped_config') return 'err';
    return 'mute';
  }
  function emptyRow(cols, msg) {
    return '<tr><td colspan="' + cols + '" class="empty">' + esc(msg) + '</td></tr>';
  }
  function fmtTime(v) {
    if (!v) return '-';
    return String(v).replace('T', ' ').slice(0, 19);
  }
  function initWho() {
    var el = document.getElementById('ao-who');
    if (!el) return;
    try {
      var u = JSON.parse(localStorage.getItem('currentUser') || '{}');
      el.textContent = (u.name || u.username || u.account || '') + (u.tenantCode ? ' / ' + u.tenantCode : '');
    } catch (e) { el.textContent = ''; }
  }

  // ---------------- 页签切换 ----------------
  function switchTab(name) {
    var tabs = document.querySelectorAll('[id^="ao-tab-"]');
    tabs.forEach(function (t) { t.classList.remove('active'); });
    var section = document.getElementById('ao-tab-' + name);
    var btn = document.getElementById('ao-tab-btn-' + name);
    if (section) section.classList.add('active');
    if (btn) btn.classList.add('active');
    if (name === 'conversations') loadConversations();
    else if (name === 'tickets') loadTickets();
    else if (name === 'bindings') loadBindings();
    else if (name === 'channels') loadChannels();
    else if (name === 'quality') loadQuality();
  }

  // ---------------- 会话观察 ----------------
  function renderConversations(rows) {
    var tb = document.getElementById('ao-conv-table');
    if (!tb) return;
    var head = '<thead><tr><th>租户</th><th>外部联系人</th><th>渠道</th><th>消息数</th>'
      + '<th>最后意图</th><th>最后回复状态</th><th>最后时间</th></tr></thead>';
    if (!rows || !rows.length) {
      tb.innerHTML = head + '<tbody>' + emptyRow(7, '暂无会话记录') + '</tbody>';
      return;
    }
    var body = rows.map(function (r) {
      return '<tr>'
        + '<td>' + esc(r.tenantId) + '</td>'
        + '<td>' + esc(r.externalUserid) + '</td>'
        + '<td>' + esc(r.channel) + '</td>'
        + '<td>' + esc(r.msgCount) + '</td>'
        + '<td>' + esc(r.lastIntent || '-') + '</td>'
        + '<td>' + tagOf(AD.agentReplyStatusText ? AD.agentReplyStatusText(r.lastReplyStatus) : r.lastReplyStatus,
          toneOfStatus(r.lastReplyStatus)) + '</td>'
        + '<td>' + esc(fmtTime(r.lastAt)) + '</td>'
        + '</tr>';
    }).join('');
    tb.innerHTML = head + '<tbody>' + body + '</tbody>';
  }
  function loadConversations() {
    var params = {};
    var ext = val('ao-conv-ext');
    if (ext) params.externalUserid = ext;
    return apiCall('get', EP.AGENT_CONVERSATIONS, params).then(function (rows) {
      _conversations = Array.isArray(rows) ? rows : [];
      renderConversations(_conversations);
      return _conversations;
    }).catch(function (e) { toast('会话加载失败：' + (e && e.message ? e.message : '未知错误')); return []; });
  }

  // ---------------- 工单与提醒 ----------------
  function renderTickets(rows) {
    var tb = document.getElementById('ao-ticket-table');
    if (!tb) return;
    var head = '<thead><tr><th>工单号</th><th>租户</th><th>意图 / 原因</th><th>状态</th>'
      + '<th>接管人</th><th>企微推送</th><th>站内留痕</th><th>创建时间</th><th>操作</th></tr></thead>';
    if (!rows || !rows.length) {
      tb.innerHTML = head + '<tbody>' + emptyRow(9, '暂无转人工工单') + '</tbody>';
      return;
    }
    var notifyText = AD.agentNotifyStatusText || function (v) { return v; };
    var ticketText = AD.agentTicketStatusText || function (v) { return v; };
    var body = rows.map(function (r) {
      var id = esc(r.ticketId);
      var ops = '';
      if (r.status !== 'closed') {
        ops = '<button class="btn small" onclick="window.agentOpsOpenTicketAction(\'' + id + '\',\'takeover\')">接管</button> '
          + '<button class="btn small primary" onclick="window.agentOpsOpenTicketAction(\'' + id + '\',\'reply\')">回复</button> '
          + '<button class="btn small danger" onclick="window.agentOpsRunTicketAction(\'' + id + '\',\'close\')">关闭</button>';
      } else {
        ops = '<span class="muted">已归档</span>';
      }
      return '<tr>'
        + '<td>' + id + '</td>'
        + '<td>' + esc(r.tenantId) + '</td>'
        + '<td>' + esc(r.intent || '-') + '<br><span class="muted">' + esc(r.reason || '') + '</span></td>'
        + '<td>' + tagOf(ticketText(r.status), toneOfStatus(r.status)) + '</td>'
        + '<td>' + esc(r.assignee || '-') + '</td>'
        + '<td>' + tagOf(notifyText(r.notifyWecomStatus), toneOfStatus(r.notifyWecomStatus)) + '</td>'
        + '<td>' + tagOf(notifyText(r.notifyInboxStatus), toneOfStatus(r.notifyInboxStatus)) + '</td>'
        + '<td>' + esc(fmtTime(r.createdAt)) + '</td>'
        + '<td>' + ops + '</td>'
        + '</tr>';
    }).join('');
    tb.innerHTML = head + '<tbody>' + body + '</tbody>';
  }
  function loadTickets() {
    var params = {};
    var st = val('ao-ticket-status');
    if (st) params.status = st;
    return apiCall('get', EP.AGENT_TICKETS, params).then(function (rows) {
      _tickets = Array.isArray(rows) ? rows : [];
      renderTickets(_tickets);
      return _tickets;
    }).catch(function (e) { toast('工单加载失败：' + (e && e.message ? e.message : '未知错误')); return []; });
  }
  function openTicketAction(ticketId, action) {
    _ticketAction = { id: ticketId, action: action };
    var panel = document.getElementById('ao-ticket-action-panel');
    var title = document.getElementById('ao-ticket-action-title');
    var btn = document.getElementById('ao-ticket-submit');
    if (!panel) return;
    if (title) title.textContent = '工单 ' + ticketId + ' · ' + (action === 'reply' ? '人工回复' : '坐席接管');
    if (btn) btn.textContent = action === 'reply' ? '提交回复' : '确认接管';
    setVal('ao-ticket-content', '');
    panel.style.display = '';
  }
  function closeTicketAction() {
    _ticketAction = null;
    var panel = document.getElementById('ao-ticket-action-panel');
    if (panel) panel.style.display = 'none';
  }
  function submitTicketAction() {
    if (!_ticketAction) return;
    var id = _ticketAction.id;
    var action = _ticketAction.action;
    var body = {};
    if (action === 'takeover') body.assignee = val('ao-ticket-assignee');
    if (action === 'reply') body.content = val('ao-ticket-content');
    var url = action === 'reply' ? EP.AGENT_TICKET_REPLY(id) : EP.AGENT_TICKET_TAKEOVER(id);
    apiCall('post', url, body).then(function () {
      toast('操作成功：' + id);
      closeTicketAction();
      loadTickets();
    }).catch(function (e) { toast('操作失败：' + (e && e.message ? e.message : '未知错误')); });
  }
  function runTicketAction(ticketId, action) {
    if (action !== 'close') { toast('不支持的工单快捷操作：' + action); return; }
    apiCall('post', EP.AGENT_TICKET_CLOSE(ticketId), {}).then(function () {
      toast('工单已关闭：' + ticketId);
      loadTickets();
    }).catch(function (e) { toast('关闭失败：' + (e && e.message ? e.message : '未知错误')); });
  }

  // ---------------- 绑定审核（2C）----------------
  function renderBindings(rows) {
    var tb = document.getElementById('ao-binding-table');
    if (!tb) return;
    var head = '<thead><tr><th>绑定ID</th><th>租户</th><th>外部联系人</th><th>学生UUID</th>'
      + '<th>学生姓名</th><th>绑定来源</th><th>审核状态</th><th>创建时间</th><th>操作</th></tr></thead>';
    if (!rows || !rows.length) {
      tb.innerHTML = head + '<tbody>' + emptyRow(9, '暂无家长绑定记录') + '</tbody>';
      return;
    }
    var srcText = AD.agentBindSourceText || function (v) { return v; };
    var body = rows.map(function (r) {
      var id = esc(r.bindingId);
      var ops = r.verified === true
        ? '<button class="btn small danger" onclick="window.agentOpsOpenBindingAction(' + id + ',\'unbind\')">解绑</button>'
        : '<button class="btn small primary" onclick="window.agentOpsRunBindingAudit(' + id + ',\'approve\')">通过</button> '
          + '<button class="btn small" onclick="window.agentOpsOpenBindingAction(' + id + ',\'rebind\')">改绑</button> '
          + '<button class="btn small danger" onclick="window.agentOpsRunBindingAudit(' + id + ',\'reject\')">驳回</button>';
      return '<tr>'
        + '<td>' + id + '</td>'
        + '<td>' + esc(r.tenantId) + '</td>'
        + '<td>' + esc(r.externalUserid || '-') + '</td>'
        + '<td>' + esc(r.studentId || '-') + '</td>'
        + '<td>' + esc(r.studentName || '-') + '</td>'
        + '<td>' + tagOf(srcText(r.bindSource), r.verified === true ? 'ok' : 'warn') + '</td>'
        + '<td>' + tagOf(r.verified === true ? '已核对' : '待审核', r.verified === true ? 'ok' : 'warn') + '</td>'
        + '<td>' + esc(fmtTime(r.createdAt)) + '</td>'
        + '<td>' + ops + '</td>'
        + '</tr>';
    }).join('');
    tb.innerHTML = head + '<tbody>' + body + '</tbody>';
  }
  function loadBindings() {
    return apiCall('get', EP.AGENT_BINDINGS, {}).then(function (rows) {
      renderBindings(Array.isArray(rows) ? rows : []);
      return rows;
    }).catch(function (e) { toast('绑定列表加载失败：' + (e && e.message ? e.message : '未知错误')); return []; });
  }
  function openBindingAction(bindingId, action) {
    _bindingAction = { id: bindingId, action: action };
    var panel = document.getElementById('ao-binding-action-panel');
    var title = document.getElementById('ao-binding-action-title');
    var btn = document.getElementById('ao-binding-submit');
    if (!panel) return;
    if (title) title.textContent = '绑定 ' + bindingId + ' · ' + (action === 'rebind' ? '改绑学生' : '解绑确认');
    if (btn) btn.textContent = action === 'rebind' ? '提交改绑' : '确认解绑';
    setVal('ao-binding-student', '');
    setVal('ao-binding-reason', '');
    panel.style.display = '';
  }
  function closeBindingAction() {
    _bindingAction = null;
    var panel = document.getElementById('ao-binding-action-panel');
    if (panel) panel.style.display = 'none';
  }
  function runBindingAudit(bindingId, action, extra) {
    var body = { bindingId: Number(bindingId), action: action };
    if (extra && extra.studentId) body.studentId = extra.studentId;
    if (extra && extra.reason) body.reason = extra.reason;
    apiCall('post', EP.AGENT_BINDINGS_AUDIT, body).then(function (res) {
      toast((res && res.message) ? res.message : '审核完成');
      closeBindingAction();
      loadBindings();
    }).catch(function (e) { toast('审核失败：' + (e && e.message ? e.message : '未知错误')); });
  }
  function submitBindingAudit() {
    if (!_bindingAction) return;
    runBindingAudit(_bindingAction.id, _bindingAction.action, {
      studentId: val('ao-binding-student'),
      reason: val('ao-binding-reason')
    });
  }

  // ---------------- 渠道与配置（3B / 4D）----------------
  function renderChannels(rows) {
    var tb = document.getElementById('ao-channel-table');
    if (!tb) return;
    var head = '<thead><tr><th>configId</th><th>租户</th><th>类型</th><th>corpId / agentId</th>'
      + '<th>时区</th><th>状态</th><th>开关</th><th>留存天数</th><th>回调凭据</th><th>应用Secret</th><th>操作</th></tr></thead>';
    if (!rows || !rows.length) {
      tb.innerHTML = head + '<tbody>' + emptyRow(11, '尚未配置企微渠道（请在上方表单新增）') + '</tbody>';
      return;
    }
    var body = rows.map(function (r) {
      var id = esc(r.configId);
      return '<tr>'
        + '<td>' + id + '</td>'
        + '<td>' + esc(r.tenantId) + '</td>'
        + '<td>' + esc(r.channelType) + '</td>'
        + '<td>' + esc(r.corpId) + ' / ' + esc(r.agentId) + '</td>'
        + '<td>' + esc(r.timeZone || 'Asia/Shanghai') + '</td>'
        + '<td>' + esc(r.status) + '</td>'
        + '<td>' + tagOf(r.enabled ? '启用' : '停用', r.enabled ? 'ok' : 'mute') + '</td>'
        + '<td>' + (r.messageRetentionDays ? esc(r.messageRetentionDays) + ' 天' : '跟随平台') + '</td>'
        + '<td>' + tagOf(r.hasCredentials ? '已配置' : '未配置', r.hasCredentials ? 'ok' : 'warn') + '</td>'
        + '<td>' + tagOf(r.hasSecret ? '已配置' : '回退环境变量', r.hasSecret ? 'ok' : 'mute') + '</td>'
        + '<td><button class="btn small" onclick="window.agentOpsFillChannelForm(' + id + ')">填入表单</button></td>'
        + '</tr>';
    }).join('');
    tb.innerHTML = head + '<tbody>' + body + '</tbody>';
  }
  function fillChannelForm(id) {
    var rows = _channels;
    var hit = rows.filter(function (r) { return String(r.configId) === String(id); })[0];
    if (!hit) return;
    setVal('ao-ch-id', hit.configId);
    setVal('ao-ch-tenant', hit.tenantId);
    setVal('ao-ch-type', hit.channelType || 'wecom_group');
    setVal('ao-ch-corp', hit.corpId);
    setVal('ao-ch-agent', hit.agentId);
    // 凭据加密存储不回显：编辑时必须重新填写 token / encodingAesKey
    setVal('ao-ch-token', '');
    setVal('ao-ch-aeskey', '');
    // secret 可选且加密存储不回显：留空表示保持原值
    setVal('ao-ch-secret', '');
    setVal('ao-ch-tz', hit.timeZone || 'Asia/Shanghai');
    setVal('ao-ch-status', hit.status || 'active');
    setVal('ao-ch-enabled', hit.enabled ? '1' : '0');
    setVal('ao-ch-retention', hit.messageRetentionDays);
    toast('已填入渠道 ' + id + '（凭据需重新填写）');
  }
  function resetChannelForm() {
    ['ao-ch-id', 'ao-ch-tenant', 'ao-ch-corp', 'ao-ch-agent', 'ao-ch-token', 'ao-ch-aeskey', 'ao-ch-secret', 'ao-ch-retention']
      .forEach(function (id) { setVal(id, ''); });
    setVal('ao-ch-type', 'wecom_group');
    setVal('ao-ch-tz', 'Asia/Shanghai');
    setVal('ao-ch-status', 'active');
    setVal('ao-ch-enabled', '1');
  }
  function loadChannels() {
    return apiCall('get', EP.AGENT_CHANNELS, {}).then(function (rows) {
      var list = Array.isArray(rows) ? rows : [];
      _channels = list;
      renderChannels(list);
      return list;
    }).catch(function (e) { toast('渠道加载失败：' + (e && e.message ? e.message : '未知错误')); return []; });
  }
  function saveChannel() {
    var body = {
      configId: numOrNull(val('ao-ch-id')),
      tenantId: numOrNull(val('ao-ch-tenant')),
      channelType: val('ao-ch-type'),
      corpId: val('ao-ch-corp'),
      agentId: val('ao-ch-agent'),
      token: val('ao-ch-token'),
      encodingAesKey: val('ao-ch-aeskey'),
      secret: val('ao-ch-secret') || null,
      timeZone: val('ao-ch-tz') || 'Asia/Shanghai',
      status: val('ao-ch-status') || 'active',
      enabled: val('ao-ch-enabled') === '1',
      messageRetentionDays: numOrNull(val('ao-ch-retention'))
    };
    apiCall('post', EP.AGENT_CHANNELS_SAVE, body).then(function () {
      toast('渠道保存成功');
      resetChannelForm();
      loadChannels();
    }).catch(function (e) { toast('渠道保存失败：' + (e && e.message ? e.message : '未知错误')); });
  }
  function loadConfigForm() {
    return apiCall('get', EP.AGENT_CONFIG, {}).then(function (cfg) {
      if (!cfg) return;
      setVal('ao-cfg-enabled', cfg.enabled ? '1' : '0');
      setVal('ao-cfg-tz', cfg.timeZone || 'Asia/Shanghai');
      setVal('ao-cfg-retention', cfg.messageRetentionDays);
      toast('已读取当前租户开关与留存配置');
      return cfg;
    }).catch(function (e) { toast('配置读取失败：' + (e && e.message ? e.message : '未知错误')); return null; });
  }
  function updateConfig() {
    var body = {
      tenantId: numOrNull(val('ao-cfg-tenant')),
      enabled: val('ao-cfg-enabled') === '1',
      timeZone: val('ao-cfg-tz'),
      messageRetentionDays: numOrNull(val('ao-cfg-retention'))
    };
    apiCall('post', EP.AGENT_CONFIG_UPDATE, body).then(function () {
      toast('开关与留存配置已保存');
      loadChannels();
    }).catch(function (e) { toast('配置保存失败：' + (e && e.message ? e.message : '未知错误')); });
  }

  // ---------------- 质检与指标 ----------------
  function renderQuality(m) {
    var box = document.getElementById('ao-quality-cards');
    if (!box) return;
    function card(label, value, warn) {
      return '<div class="card"><div class="k">' + esc(label) + '</div>'
        + '<div class="v' + (warn ? ' warn' : '') + '">' + esc(value) + '</div></div>';
    }
    function pct(v) { return v === null || v === undefined ? '-' : v + '%'; }
    box.innerHTML = card('当前页会话数', m.conversationCount)
      + card('自动解决率（当前页）', pct(m.autoResolveRate))
      + card('转人工率（当前页）', pct(m.handoffRate), true)
      + card('工单总数', m.ticketCount)
      + card('待处理 / 处理中', m.pendingCount + ' / ' + m.processingCount, m.pendingCount > 0)
      + card('企微推送到达率', pct(m.wecomSentRate))
      + card('站内留痕到达率', pct(m.inboxSentRate))
      + card('已关闭工单', m.closedCount);
  }
  function loadQuality() {
    return Promise.all([loadConversations(), loadTickets()]).then(function (res) {
      var m = AD.agentQualityMetrics ? AD.agentQualityMetrics(res[0], res[1]) : {};
      renderQuality(m);
      return m;
    });
  }
  function openBindingSubmit() {
    ['ao-binding-submit-tenant', 'ao-binding-submit-external', 'ao-binding-submit-student',
     'ao-binding-submit-unionid', 'ao-binding-submit-openid',
     'ao-binding-submit-name', 'ao-binding-submit-phone'].forEach(function (id) { setVal(id, ''); });
    var panel = document.getElementById('ao-binding-submit-panel');
    if (panel) panel.style.display = '';
  }
  function closeBindingSubmit() {
    var panel = document.getElementById('ao-binding-submit-panel');
    if (panel) panel.style.display = 'none';
  }
  function submitBindingRequest() {
    var body = {
      tenantId: numOrNull(val('ao-binding-submit-tenant')),
      externalUserid: val('ao-binding-submit-external'),
      studentId: val('ao-binding-submit-student'),
      studentName: val('ao-binding-submit-name'),
      guardianPhone: val('ao-binding-submit-phone')
    };
    var unionid = val('ao-binding-submit-unionid');
    var openid = val('ao-binding-submit-openid');
    if (unionid) body.unionid = unionid;
    if (openid) body.openid = openid;
    apiCall('post', EP.AGENT_BINDINGS_SUBMIT, body).then(function (res) {
      toast((res && res.message) ? res.message : '绑定申请已提交，待教务审核');
      closeBindingSubmit();
      loadBindings();
    }).catch(function (e) { toast('提交绑定申请失败：' + (e && e.message ? e.message : '未知错误')); });
  }

  function refreshAll() {
    switchTab('conversations');
    loadTickets();
    loadBindings();
    loadChannels();
    loadConfigForm();
  }

  window.agentOpsSwitchTab = switchTab;
  window.agentOpsLoadConversations = loadConversations;
  window.agentOpsLoadTickets = loadTickets;
  window.agentOpsOpenTicketAction = openTicketAction;
  window.agentOpsCloseTicketAction = closeTicketAction;
  window.agentOpsSubmitTicketAction = submitTicketAction;
  window.agentOpsRunTicketAction = runTicketAction;
  window.agentOpsLoadBindings = loadBindings;
  window.agentOpsOpenBindingAction = openBindingAction;
  window.agentOpsCloseBindingAction = closeBindingAction;
  window.agentOpsRunBindingAudit = runBindingAudit;
  window.agentOpsSubmitBindingAudit = submitBindingAudit;
  window.agentOpsOpenBindingSubmit = openBindingSubmit;
  window.agentOpsCloseBindingSubmit = closeBindingSubmit;
  window.agentOpsSubmitBindingRequest = submitBindingRequest;
  window.agentOpsLoadChannels = loadChannels;
  window.agentOpsFillChannelForm = fillChannelForm;
  window.agentOpsResetChannelForm = resetChannelForm;
  window.agentOpsSaveChannel = saveChannel;
  window.agentOpsLoadConfigForm = loadConfigForm;
  window.agentOpsUpdateConfig = updateConfig;
  window.agentOpsLoadQuality = loadQuality;
  window.agentOpsRefreshAll = refreshAll;

  initWho();
  loadConversations();
})();
