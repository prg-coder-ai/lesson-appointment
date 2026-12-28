// 跨端共享：API 路径约定与响应解包（无网络依赖，纯函数）
// normalizeUrl / unwrapResult 与 frontend/js/public/utility_request.js 行为保持一致。

export const API_V1 = '/api/v1';

// 绝对地址原样；已是 /api/v1 原样；旧 /api/* 升 v1；裸 /xxx 补 /api/v1
export function normalizeUrl(url) {
  if (!url) return url;
  if (/^https?:\/\//i.test(url)) return url;
  if (url.indexOf('/api/v1') === 0) return url;
  if (url.indexOf('/api/') === 0) return '/api/v1' + url.slice(4);
  if (url.charAt(0) === '/') return '/api/v1' + url;
  return url;
}

// 业务响应解包：后端统一 { code, data, message }；code===200 取 data，否则抛错
export function unwrapResult(res) {
  if (res && res.code === 200) return res.data;
  const err = new Error((res && (res.message || res.msg)) || '操作失败');
  err.code = res && res.code;
  err.raw = res;
  throw err;
}

// 端点路径常量（与现有 frontend 调用保持一致；message-service 的端点走 msgBase）
export const ENDPOINTS = {
  AUTH_LOGIN: '/auth/login',
  AUTH_LOGOUT: '/auth/logout',
  AUTH_REFRESH: '/auth/refreshToken',
  AUTH_KICK: (uid) => `/auth/kick/${uid}`,
  // 微信登录/绑定/注册/解绑：authController 的 /auth/* 端点。
  // 2026-10-13 解除屏蔽：openid 存独立的 wx_userid 表（user 表零改动），
  // 不再是老方案「ALTER TABLE user 加 wx_openid 列」。
  AUTH_WECHAT_LOGIN: '/auth/wechat-login',
  AUTH_BIND_WECHAT: '/auth/bind-wechat',
  AUTH_WECHAT_REGISTER: '/auth/wechat-register',
  AUTH_UNBIND_WECHAT: '/auth/unbind-wechat',
  AUTH_WECHAT_STATUS: '/auth/wechat-status',
  // 微信直接注册账号首次设置登录密码（成功后 bind_source 降级 manual，方可解绑）
  AUTH_WECHAT_SET_PASSWORD: '/auth/wechat/set-password',
  // PC 扫码登录/绑定（2026-10-14 P2，网站应用 snsapi_login，均免登录）
  AUTH_WECHAT_QR: '/auth/wechat/qr',
  AUTH_WECHAT_QR_STATUS: '/auth/wechat/qr/status',
  AUTH_WECHAT_PC_CALLBACK: '/auth/wechat/pc-callback',
  // 获客渠道归因上报（小程序 core/acquisition.js 已埋点，后端 2026-10-13 补实现）
  TRACK_ATTRIBUTION: '/api/v1/user/attribution',
  ACCOUNT_EXIST: (acc) => `/user/account/exist?account=${encodeURIComponent(acc)}`,
  TERM_MAP: (lang) => `/api/v1/term/map?lang=${encodeURIComponent(lang || 'zh')}`,
  // 授课语言枚举（2026-10-25）：平台内置六项（英语/法语/汉语/德语/西班牙语/土耳其语）+ 租户自定义。
  // 语义是「用哪种语言上课」，与 classType（课程/咨询类型，显示词走 sys_term 按行业渲染）是两回事，
  // 列表**不经过 term**——否则法律租户的授课语言会显示成「劳动」。
  WORK_LANGUAGE_LIST: '/work-language/list',
  WORK_LANGUAGE_SAVE: '/work-language/save',
  WORK_LANGUAGE_DELETE: (id) => `/work-language/delete/${id}`,
  TENANT_INDUSTRY: (tCode) => `/api/v1/tenant/industry${tCode ? '?tenantCode=' + encodeURIComponent(tCode) : ''}`,
  TENANT_NAME: (tCode) => `/api/v1/tenant/name?tenantCode=${encodeURIComponent(tCode)}`,
  // 租户只读信息（各角色可用）：GET 当前登录者所属租户（含 tenantCode / expireTime 租期 / packageId / status）
  TENANT_CURRENT: '/api/v1/tenant/current',
  // 全部租户（PLATFORM_ONLY：后端 checkPlatformAdmin）。平台管理员用「租户ID → 公司名」映射，
  // 例如消息详情里展示「发送方租户」；非平台管理员调用会被服务端挡下（403）。
  TENANT_LIST: '/api/v1/tenant/list',
  // 租户套餐（各角色可用，传自己 tenantId）：GET 某租户实际持有的套餐（各资源限额与当前数量）
  TENANT_PACKAGE_BY_TENANT: (tid) => `/api/v1/tenant/package/tenant/${tid}`,
  // 套餐模板详情（admin/platform_admin 可查）：GET 套餐模板名称等，用于把 packageId 转成可读"套餐"名
  PACKAGE_TEMPLATE_GET: (id) => `/api/v1/package/template/${id}`,
  // —— 推广体系（2026-10-13 二期，PromoController @RequestMapping("/api/v1/promo")）——
  // 注意分两组：免登录（VALIDATE/REGISTER_*）与需登录（CODE/MY_CODES/ACHIEVEMENT/CONVERSIONS/OVERVIEW）。
  // 校验推广码：GET ?code=&touch=1；touch=1 时后端点击数 +1（前端按 ref 去重只传一次）。
  PROMO_VALIDATE_CODE: (code, touch) =>
    `/api/v1/promo/referral/validate?code=${encodeURIComponent(code || '')}${touch ? '&touch=1' : ''}`,
  // 生成/获取我的推广码：POST { pathType }（1=平台码自助建租户 2=租户码加入本租户）。
  // 租户码的目标租户由服务端从令牌派生，不接受客户端传值（防给任意租户生成码刷业绩）。
  PROMO_GENERATE_CODE: '/api/v1/promo/referral/code',
  PROMO_MY_CODES: '/api/v1/promo/referral/my-codes',
  PROMO_ACHIEVEMENT: '/api/v1/promo/achievement',
  PROMO_CONVERSIONS: (pageNum, pageSize) =>
    `/api/v1/promo/conversions?pageNum=${encodeURIComponent(pageNum || 1)}&pageSize=${encodeURIComponent(pageSize || 20)}`,
  // 全部推广者排行（platform_admin）
  PROMO_OVERVIEW: (pageNum, pageSize) =>
    `/api/v1/promo/achievement/overview?pageNum=${encodeURIComponent(pageNum || 1)}&pageSize=${encodeURIComponent(pageSize || 20)}`,
  // 租户推广统计（租户管理员，2026-10-13 双码）：本租户租户码的加入漏斗 + 推广人明细
  PROMO_TENANT_STATS: '/api/v1/promo/achievement/tenant',
  // 平台推广统计（platform_admin，2026-10-13 双码）：全平台合计 + 推广者排行 + 最近转化
  PROMO_PLATFORM_STATS: '/api/v1/promo/achievement/platform',
  // 路径1：自助建租户 + 首管理员（免登录）
  PROMO_REGISTER_TENANT: '/api/v1/promo/register-tenant',
  // 路径2：加入指定租户（免登录，student/teacher 待审批）
  PROMO_REGISTER_USER: '/api/v1/promo/register-user',
  // —— 协议 / 隐私政策（Phase 2 小程序签署）——
  // 公开阅读（免登录，四处白名单）：GET ?type=&lang=&tenant=
  LEGAL_DOC: (type, lang, tenant) =>
    `/api/v1/legal/doc?type=${encodeURIComponent(type || 'user_agreement')}` +
    `&lang=${encodeURIComponent(lang || 'zh')}` +
    (tenant ? `&tenant=${encodeURIComponent(tenant)}` : ''),
  // 签署留痕（需登录，SUBJECT_USER 由令牌派生）：POST { docType, channel }
  LEGAL_ACCEPT: '/api/v1/legal/accept',
  // 行业字典选项（免登录）：推广落地页「免费体验注册」的所属行业下拉数据源，
  // 仅返回启用行业的 id/code/name。与需平台管理员登录的 /industry/list 分开。
  INDUSTRY_OPTIONS: '/api/v1/industry/options',
  // 用账号反查租户编码（本人或管理员）：GET ?account=
  TENANT_CODE_BY_ACCOUNT: (acc) => `/api/v1/tenant/code-by-account?account=${encodeURIComponent(acc || '')}`,
  // 校验租户编码是否有效（免登录）：GET ?code=
  TENANT_VALIDATE_CODE: (code) => `/api/v1/tenant/validate-code?code=${encodeURIComponent(code || '')}`,
  CHANGE_PWD: '/user/account/changePassword',
  // —— 用户管理（业务端，租户/平台管理员）——
  // 后端 UserController：GET /page（租户隔离，按 role 过滤）；GET /platformPage（跨租户，仅平台管理员）
  USER_PAGE: '/api/v1/user/page',
  USER_PLATFORM_PAGE: '/api/v1/user/platformPage',
  // 用户状态变更（POST { userId, status }）：status ∈ active/pending/frozen/inactive。
  // 与 Web 端 admin-user.js 的 confirmTeacher/disableTeacher/deleteTeacher 同源（同一端点、同一取值域）。
  USER_UPDATE_STATUS: '/api/v1/user/updateStatus',
  // 管理员代管改密（POST ?userId=&password=[&oldPassword]）：管理员重置为默认密码走这条，免原密码；
  // 不用 /auth/password/reset —— 那个端点硬编码固定值且平台管理员 tenantId=0 匹配不到行（见 UserService.resetPassword）。
  // 用户名（展示用）：GET 返回单值姓名字符串；与 frontend/js/public/api.js getUserNameById 同源。
  // 「今日课程」要把 studentId/teacherId 渲染成人名，靠它逐个解析（带缓存，避免重复请求）。
  USER_NAME: (id) => `/api/v1/user/name/${encodeURIComponent(id || '')}`,
  // 批量用户摘要（消息中心「接收人列表」按 id 反查姓名/账号）：ids 传数组或逗号分隔串（服务端上限 200）。
  // 权限 ALL_ROLES；account 仅管理员下发（服务端按 token 角色裁定，前端无法越权索取）。
  // 在 api 主模块（/api/v1/user 单数），与 MSG_* 不同服务，故走 apiBase(8081)。
  USER_BRIEFS: (ids) => '/api/v1/user/briefs?ids=' + encodeURIComponent(Array.isArray(ids) ? ids.join(',') : (ids || '')),
  // —— 课程 / 排期（业务端）——
  COURSE_LIST: '/api/v1/course/list',
  COURSE_PAGE: '/api/v1/course/page',
  COURSE_DETAIL: (id) => `/api/v1/course/${id}`,
  // 排期：ScheduleController @RequestMapping("/api/v1/schedule")，路径无 course 前缀。
  // admin 排期页（package-admin/schedule）用 SCHEDULE_LIST；teacher 端增改走下方“排期”分组的 SCHEDULE_CREATE/SCHEDULE_UPDATE。
  // 已清理早期误写的冗余别名 SCHEDULE_ADD/SCHEDULE_EDIT（与 CREATE/UPDATE 重复且易误导）。
  SCHEDULE_LIST: '/api/v1/schedule/list',
  // 按课程查排期（学生「课程预订」选课后的排期列表）：ScheduleController#getScheduleByCourseId。
  // 注意：该端点方法签名里 @RequestHeader("Authorization") token 是**必填**，
  // 所以调用方不能传 tokenOnly（否则不带 Bearer → 400/500），必须带登录态。
  // 只返回 Result<List<ScheduleCreateDTO>>（数组，不是分页对象），status 为空表示不过滤。
  SCHEDULE_SELECT_BY_COURSE: (courseId, status) =>
    `/api/v1/schedule/selectByCourseId/${encodeURIComponent(courseId || '')}`
    + (status ? `?status=${encodeURIComponent(status)}` : ''),
  // —— 课程模板（业务端，管理员/教师，TemplateController）——
  // 后端 @RequestMapping("/api/v1/course/template") + @GetMapping("/list")，响应 Result<List<CourseTemplate>>
  COURSE_TEMPLATE_LIST: '/api/v1/course/template/list',
  // —— 预约（业务端）——
  BOOKING_CREATE: '/api/v1/course/booking/create',
  BOOKING_PAGE: '/api/v1/course/booking/page',
  BOOKING_LIST: '/api/v1/course/booking/list',
  BOOKING_DETAIL: (id) => `/api/v1/course/booking/${id}`,
  BOOKING_UPDATE_STATUS: '/api/v1/course/booking/updateStatus',
  // 某排期「已占席位」数：BookingController#getBookingCountBySchedule，返回 Result<Integer>。
  // 口径 = 只统计占位状态（BOOKING/BOOKED/CANCELING…），候补(waiting)/已取消/被拒/已删除都不算，
  // 因此「剩余名额 = 排期 availableSites − 本接口返回值」，见 shared/domain/bookingState.js。
  BOOKING_COUNT_BY_SCHEDULE: (scheduleId) =>
    `/api/v1/course/booking/countByScheduleId/${encodeURIComponent(scheduleId || '')}`,
  // —— 教师简介（业务端）——
  // 后端 TeacherPublishedProfileController：GET /list、GET /latest-public（kebab-case，注意非 latestPublic）
  TEACHER_PUBLISHED_LIST: (tid) => `/api/v1/teacher/published/list?teacherId=${encodeURIComponent(tid)}`,
  TEACHER_PUBLISHED_LATEST: (tid) => `/api/v1/teacher/published/latest-public?teacherId=${encodeURIComponent(tid)}`,
  // —— 管理端概览（业务端）——
  DASHBOARD_OVERVIEW: '/api/v1/dashboard/overview',
  DASHBOARD_TENANT_USAGE: (tid) => `/api/v1/dashboard/tenant/${tid}/usage`,
  // —— 管理端数据总览统计（租户隔离，package-admin/dashboard 页用）——
  // 后端对应 User/Course/Booking/Appointment 各 Controller 的 /statistical/byMonth 与 /statistical/listByDays。
  STAT_USER_BY_MONTH: (year, month) => `/api/v1/user/statistical/byMonth?year=${encodeURIComponent(year)}&month=${encodeURIComponent(month)}`,
  STAT_COURSE_BY_MONTH: (year, month) => `/api/v1/course/statistical/byMonth?year=${encodeURIComponent(year)}&month=${encodeURIComponent(month)}`,
  STAT_BOOKING_BY_MONTH: (year, month) => `/api/v1/course/booking/statistical/byMonth?year=${encodeURIComponent(year)}&month=${encodeURIComponent(month)}`,
  STAT_APPOINT_BY_MONTH: (year, month) => `/api/v1/course/appointment/statistical/byMonth?year=${encodeURIComponent(year)}&month=${encodeURIComponent(month)}`,
  // 今日（近 N 天）课次：复用 listByDays 列表接口，dashboard.js 取数组长度作为今日课次计数
  STAT_APPOINT_ON_DAYS: (days) => `/api/v1/course/appointment/statistical/listByDays?days=${encodeURIComponent(days)}`,
  // —— 以下走 message-service（msgBase）——
  MSG_SEND: '/api/v1/messages/send',
  // 收件箱列表（分页/筛选）
  MSG_INBOX: (uid, qs) => {
    const base = `/api/v1/users/${encodeURIComponent(uid)}/inbox`;
    if (!qs) return base;
    const s = Object.keys(qs).filter(k => qs[k] !== undefined && qs[k] !== null && qs[k] !== '')
      .map(k => encodeURIComponent(k) + '=' + encodeURIComponent(qs[k])).join('&');
    return s ? base + '?' + s : base;
  },
  MSG_UNREAD: (uid) => `/api/v1/users/${encodeURIComponent(uid)}/inbox/unread-count`,
  MSG_DETAIL: (uid, mid) => `/api/v1/users/${encodeURIComponent(uid)}/messages/${mid}`,
  MSG_READ: (uid, mid) => `/api/v1/users/${encodeURIComponent(uid)}/messages/${mid}/read`,
  MSG_UNREAD_SET: (uid, mid) => `/api/v1/users/${encodeURIComponent(uid)}/messages/${mid}/unread`,
  MSG_STAR: (uid, mid) => `/api/v1/users/${encodeURIComponent(uid)}/messages/${mid}/star`,
  MSG_UNSTAR: (uid, mid) => `/api/v1/users/${encodeURIComponent(uid)}/messages/${mid}/unstar`,
  MSG_DELETE: (uid, mid) => `/api/v1/users/${encodeURIComponent(uid)}/messages/${mid}`,
  MSG_CATEGORIES: '/api/v1/message-categories/tree',
  // 分类 CRUD（message-service）：POST 新建 / PUT、DELETE 按 id。
  // 注意 MSG_CATEGORIES 是 tree 视图，与这里的裸前缀不是同一路径，勿混用。
  MSG_CATEGORY_CREATE: '/api/v1/message-categories',
  MSG_CATEGORY_BY_ID: (id) => `/api/v1/message-categories/${encodeURIComponent(id)}`,
  // 收件箱视图：星标列表 / 回收站列表（与 MSG_INBOX 同前缀，仅末段不同）
  MSG_STARRED: (uid) => `/api/v1/users/${encodeURIComponent(uid)}/starred`,
  MSG_DELETED_LIST: (uid) => `/api/v1/users/${encodeURIComponent(uid)}/deleted`,
  // SSE 长连接：access_token 走 query（EventSource 无法自定义请求头），
  // 注意该 token 会落到 Nginx access log，属于已知取舍（见薄弱环节报告的 P1-26）。
  MSG_SSE_CONNECT: (token) => `/api/v1/sse/connect?access_token=${encodeURIComponent(token || '')}`,
  // —— 消息中心：已发 / 批量 / 回收站 / 撤回 / 接收人（message-service）——
  // 已发列表：GET /api/v1/messages/sent（发送者视角，含接收/已读统计与是否可收回）
  MSG_SENT: '/api/v1/messages/sent',
  // 发送历史列表（管理员/租户管理员视角，本租户全部已发）：GET /api/v1/messages?status=&senderType=
  // 后端 history() 要求 isManager()；非平台管理员自动按当前租户隔离（tenantId 无需传）。
  // 列表仅含标题/发送者/时间/状态（不含接收/已读统计，统计在 delivery-status 详情）。
  MSG_LIST: '/api/v1/messages',
  // 批量已读 / 批量删除(移回收站) / 批量彻底删除：userId 维度
  MSG_BATCH_READ: (uid) => `/api/v1/users/${encodeURIComponent(uid)}/messages/read/batch`,
  MSG_BATCH_DELETE: (uid) => `/api/v1/users/${encodeURIComponent(uid)}/messages/batch`,
  MSG_BATCH_PURGE: (uid) => `/api/v1/users/${encodeURIComponent(uid)}/messages/batch/purge`,
  // 恢复(回收站→收件箱) / 彻底删除(个人副本)：userId + mid
  MSG_RESTORE: (uid, mid) => `/api/v1/users/${encodeURIComponent(uid)}/messages/${mid}/restore`,
  MSG_PURGE: (uid, mid) => `/api/v1/users/${encodeURIComponent(uid)}/messages/${mid}/purge`,
  // 列出某用户全部消息 id（供「全部已读」）：GET ?isDeleted=0
  MSG_IDS: (uid) => `/api/v1/users/${encodeURIComponent(uid)}/messages/ids`,
  // 撤回(发送者/管理员) / 管理员全局彻底删除(连同所有收件人副本与投递记录)：纯 mid，走 messages 前缀
  MSG_WITHDRAW: (mid) => `/api/v1/messages/${mid}/withdraw`,
  MSG_DELETE_GLOBAL: (mid) => `/api/v1/messages/${mid}`,
  // 单条消息投递追踪（已发详情）：接收/已读统计
  MSG_DELIVERY: (mid) => `/api/v1/messages/${mid}/delivery-status`,
  // 单条消息的接收人明细（分页）：谁收到 / 谁已读 / 何时读。
  // 权限与 delivery-status 一致（管理员或发送者本人，非平台管理员限本租户），在 message-service 内断言。
  // 返回行只含 userId + 投递/已读状态，姓名与账号另经 USER_BRIEFS 批量补齐。
  MSG_RECIPIENTS_OF: (mid, qs) => {
    const base = `/api/v1/messages/${encodeURIComponent(mid)}/recipients`;
    if (!qs) return base;
    const s = Object.keys(qs).filter(k => qs[k] !== undefined && qs[k] !== null && qs[k] !== '')
      .map(k => encodeURIComponent(k) + '=' + encodeURIComponent(qs[k])).join('&');
    return s ? base + '?' + s : base;
  },
  // 接收人 scope 解析：在 api 主模块（/api/v1/user/... 单数，不匹配 message-service 正则，走 apiBase 8081）
  MSG_RECIPIENTS: '/api/v1/user/message-recipients',
  // —— 接收台账：平台方发出的消息 → 本租户用户（接收方视角；api 主模块跨 schema 只读聚合）——
  // 为什么不放 message-service：msg_message / msg_delivery / msg_inbox 三张表的 tenant_id 记的都是
  // 「发送方租户」，**没有任何一列是「接收方租户」**；接收人归属只存在于主库 user.tenant_id。
  // 故该视图由主系统提供（见 MessageLedgerService 类注释），前端必须走 apiBase(8081)。
  // 权限：checkAdmin（平台管理员 + 租户管理员）；租户管理员恒为本租户，tenantId 入参对其无效。
  MSG_LEDGER_INBOUND: '/api/v1/msg-ledger/inbound',
  // 某条平台方消息在**本租户**的接收人明细（姓名/账号/已读状态，未读优先）
  MSG_LEDGER_RECIPIENTS: (mid, qs) => {
    const base = `/api/v1/msg-ledger/inbound/${encodeURIComponent(mid)}/recipients`;
    if (!qs) return base;
    const s = Object.keys(qs).filter(k => qs[k] !== undefined && qs[k] !== null && qs[k] !== '')
      .map(k => encodeURIComponent(k) + '=' + encodeURIComponent(qs[k])).join('&');
    return s ? base + '?' + s : base;
  },
  SENSITIVE_TEST: '/api/v1/sensitive/test',
  // 敏感词组/词的按 id 操作，以及手动刷新词库缓存（message-service）
  SENSITIVE_GROUP_BY_ID: (id) => `/api/v1/sensitive/groups/${encodeURIComponent(id)}`,
  SENSITIVE_WORD_BY_ID: (id) => `/api/v1/sensitive/words/${encodeURIComponent(id)}`,
  SENSITIVE_REFRESH: '/api/v1/sensitive/refresh',
  SENSITIVE_GROUPS: '/api/v1/sensitive/groups',
  SENSITIVE_WORDS: '/api/v1/sensitive/words',
  // —— 排期（业务端，教师/管理员）——
  SCHEDULE_CREATE: '/api/v1/schedule/create',
  SCHEDULE_UPDATE: '/api/v1/schedule/update',
  SCHEDULE_DELETE: (id) => `/api/v1/schedule/delete/${encodeURIComponent(id)}`,
  SCHEDULE_DETAIL: (id) => `/api/v1/schedule/detail/${encodeURIComponent(id)}`,
  SCHEDULE_LIST_BY_TEACHER: (tid) => `/api/v1/schedule/listByTeacher?teacherId=${encodeURIComponent(tid)}`,
  SCHEDULE_UPDATE_STATUS: '/api/v1/schedule/updateStatus',
  SCHEDULE_INC_SITE: '/api/v1/schedule/incSite',
  SCHEDULE_GENERATE: '/api/v1/schedule/generate',
  // —— 我的课堂：排期 → 课次实例（2026-11-13）——
  // 课次展开必须由服务端做（ScheduleInstances 是唯一权威实现），前端只渲染。
  // 返回项含 classroomKey（第 1 课次为裸 id、第 2 起 `sid~N`），前端拿它进课堂/拉讲稿/查回放。
  SCHEDULE_CLASS_INSTANCES: (sid) => `/api/v1/schedule/class-instances/${encodeURIComponent(sid || '')}`,
  // 补推课堂事件：排期在课堂服务里还没有课堂时（如排期建于开通课堂之前）由教师/管理员触发同步
  SCHEDULE_CLASS_SYNC: (sid) => `/api/v1/schedule/class-instances/${encodeURIComponent(sid || '')}/sync`,
  // 教师「近 N 日课次」（2026-11-30）：教师端「今日课程」以**课次为主轴**取数。
  // 与 SCHEDULE_CLASS_INSTANCES 的区别：那个是「一条排期 → 它的全部课次」（含已过去的），
  // 这个是「一个教师 → 时间窗内所有排期的课次」，并把已存在的预约挂在每个课次上
  // （booked/bookedCount/appointments），前端据此渲染「已预约 / 待预约」两种行。
  // days<=0 表示不限；非管理员传别人 teacherId 会被服务端忽略并替换为 Token 用户。
  SCHEDULE_TEACHER_INSTANCES: (tid, days) =>
    `/api/v1/schedule/teacher-class-instances?teacherId=${encodeURIComponent(tid || '')}`
    + `&days=${encodeURIComponent(days == null ? 7 : days)}`,
  // —— 课次 / 上课通知（业务端，学生/教师）——
  // 近 N 天课次列表（Web refreshAppointmentNotes 同源）；userId+role 限定当前用户
  APPOINTMENT_LIST_BY_DAYS: (days, userId, role) => {
    const p = [`days=${encodeURIComponent(days)}`];
    if (userId) p.push(`userId=${encodeURIComponent(userId)}`);
    if (role) p.push(`role=${encodeURIComponent(role)}`);
    return `/api/v1/course/appointment/statistical/listByDays?${p.join('&')}`;
  },
  // 近 N 天课次（分页版，POST @RequestBody AppointmentQueryPage）。
  // Web「今日课程」teacher 端按排期聚合展示走这个：服务端逐条分页会把同一排期拆到不同页，
  // 故需循环翻页取回全量再客户端分组（见 frontend/js/admin-AppointmentNotes.js teacher 分支）。
  APPOINTMENT_LIST_BY_DAYS_PAGE: '/api/v1/course/appointment/statistical/listByDaysByPage',
  // 课次单条状态更新：PUT { id, status }（前端 operateAppointmentStatus / 「申请改期」批量走这个）
  APPOINTMENT_UPDATE_STATUS_BY_ID: '/api/v1/course/appointment/updateStatusById',
  // 课次分页列表：POST @RequestBody AppointmentQueryPage（status/pageNum/pageSize）。
  // dashboard 用 pageNum=1&pageSize=1 取 PageResult.total 作精确计数（学生改期=cancelling、教师改期=t-cancelling）。
  APPOINTMENT_PAGE: '/api/v1/course/appointment/listByPage',
  // 某条预订下的全部课次：AppointmentController#getByBookingId，返回 Result<List<Appointment>>（数组）。
  // 学生「我的预约」逐课次延期/请假靠它：请假=PUT updateStatusById 置 'cancelling'，取消延期=置回 'active'。
  APPOINTMENT_LIST_BY_BOOKING: (bookingId) =>
    `/api/v1/course/appointment/getByBookingId?bookingId=${encodeURIComponent(bookingId || '')}`,
  // —— 上课通知规则（业务端，租户/平台管理员，NotifyRuleController @RequestMapping("/api/v1/notify-rule")）——
  // 三者都是 GET/POST 都带租户上下文，租户隔离由 MyBatis-Plus 租户插件自动完成；
  // 均要求 PLATFORM_OR_TENANT_ADMIN（AuthzRules:157-164），学生/教师调用会 403。
  // /detail  ：单个作用域的规则明细（courseId 空 = 租户默认规则）；管理端用它把历史状态
  //            noted1/noted2 翻译成「已发第 N 档·提前 X」（见 frontend/js/public/appointmentNotes.js:448）。
  // /preview ：试算某课次各档应发时刻与「已发/待发/已过期」；传 appointmentId 走真实课次
  //            （回带该档是否已发），传 courseId + lessonTime 走假设值。
  // /manual-send：管理员手动补发一次（POST { appointmentId }）。服务端按「当前距上课还有多久」
  //            自动选档，不受自动发送幂等限制（dedup_key 每次不同），可重复发；已过上课时间会被拒。
  NOTIFY_RULE_DETAIL: '/api/v1/notify-rule/detail',
  NOTIFY_RULE_PREVIEW: '/api/v1/notify-rule/preview',
  NOTIFY_RULE_MANUAL_SEND: '/api/v1/notify-rule/manual-send',
  // —— 教师公开主页（业务端，免登录公开接口）——
  TEACHER_PUBLIC_LIST: (tc) => `/api/v1/teacher/published/public-list?tenantCode=${encodeURIComponent(tc || '')}`,
  // 同上端点的**裸路径**（不带 query）：供 Web 端「用 axios params 传 tenantCode」的写法复用，
  // 既保持"一个端点只有一份字符串"，又不改变该调用点的请求形态（query 由 axios 拼）。
  TEACHER_PUBLIC_LIST_PATH: '/api/v1/teacher/published/public-list',
  TEACHER_PUBLIC_GET: (id) => `/api/v1/teacher/published/public-get?id=${encodeURIComponent(id || '')}`,
  // —— eclassroom 课堂模块（2026-10-27 阶段1：多租户特性开关）——
  // /config：各角色查本租户课堂配置（前端登录后据此显隐课堂 UI）；其余为平台管理员管理端点。
  // 课堂 API 实际请求地址用登录响应里 eclassroom.apiBaseUrl 拼接，不走 apiBase(8081)。
  ECLASSROOM_CONFIG: '/api/v1/eclassroom/config',
  ECLASSROOM_INSTANCES: '/api/v1/eclassroom/instances',
  ECLASSROOM_INSTANCE_BY_ID: (id) => `/api/v1/eclassroom/instances/${encodeURIComponent(id || '')}`,
  ECLASSROOM_TENANT_BINDING: (tenantId) => `/api/v1/eclassroom/tenant/${encodeURIComponent(tenantId || '')}`,
  ECLASSROOM_TENANT_BIND: (tenantId, instanceId) =>
    `/api/v1/eclassroom/tenant/${encodeURIComponent(tenantId || '')}/bind?instanceId=${encodeURIComponent(instanceId || '')}`,
  ECLASSROOM_TENANT_DISABLE: (tenantId) => `/api/v1/eclassroom/tenant/${encodeURIComponent(tenantId || '')}/disable`,
  ECLASSROOM_TENANT_UNBIND: (tenantId) => `/api/v1/eclassroom/tenant/${encodeURIComponent(tenantId || '')}/unbind`,
  // —— 课时账本（2026-10-28：「我的课时」页）——
  // 只读。写路径（充值/改判）本轮未开放端点。
  LESSON_BALANCE: '/api/v1/lesson/balance',
  LESSON_FLOWS: '/api/v1/lesson/flows',
  LESSON_STUDENT_BALANCE: (studentId) =>
    `/api/v1/lesson/students/${encodeURIComponent(studentId || '')}/balance`,

  // —— 在线课堂服务（classroom-service :8092，2026-10-31 收口）——
  // 背景：这批路径原先以字面量写死在 frontend/js/classroom/**（22 处），被
  // `npm run check:endpoints` 的②「硬编码防回归」判红。课堂服务是独立进程，
  // 但**端点字符串仍必须只有一份**——否则改路径时只能靠人记住去四个文件里同步。
  //
  // 调用约定（与其它端点不同，务必看清）：课堂上所有请求都是
  //   `apiBaseUrl + EP.XXX`
  // 而不是 `apiBase(8081) + EP.XXX`。apiBaseUrl 取自登录响应的
  // `eclassroom.apiBaseUrl`（见 classroom-main.js 的 window.getClassroomApiBaseUrl），
  // 前端站点按 /api/v1/{classrooms,uploads,...} 前缀把它分流到 8092。
  //
  // 因此在课堂页面里直接取裸路径（不带 host）才是对的；本文件只管路径本身。
  CLASSROOM_SUBMISSION_FILE: (scheduleId) =>
    `/api/v1/classrooms/${encodeURIComponent(scheduleId || '')}/submissions/file`,
  CLASSROOM_MATERIAL_FILE: (scheduleId) =>
    `/api/v1/classrooms/${encodeURIComponent(scheduleId || '')}/materials/file`,

  // ---- 只读三件套（2026-11-21 补：小程序「我的课堂」用；Web 侧原先各自硬编码）----
  // 课堂状态：走 ClassroomAccessGuard（管理员/本课教师/名单内成员可读）。
  // ★「加入课堂」的校验也用它，**不要**用 POST /enter —— enter 有副作用
  //   （建 membership 行 + 签到 + 回流预约侧），校验只要只读能力即可。
  CLASSROOM_STATUS: (scheduleId) =>
    `/api/v1/classrooms/${encodeURIComponent(scheduleId || '')}/status`,
  // 成员名单（Membership：userId/role/displayName/kicked）。发上课通知时要按它挑 role=student 且未踢的人。
  CLASSROOM_MEMBERS: (scheduleId) =>
    `/api/v1/classrooms/${encodeURIComponent(scheduleId || '')}/members`,
  // 讲稿列表（只读）。注意课前查常被拒：名单在**首次进入课堂**时才建立，见 my-classroom-core.js 注释。
  CLASSROOM_MATERIALS: (scheduleId) =>
    `/api/v1/classrooms/${encodeURIComponent(scheduleId || '')}/materials`,
  // 回放地址：返回签名 URL（对象存储），取不到时通常表示该课次无录制。
  CLASSROOM_PLAYBACK: (scheduleId) =>
    `/api/v1/recordings/${encodeURIComponent(scheduleId || '')}/playback`,

  // 录制接口的**根**：调用方在其后拼 `/start` 或 `/{recordingId}/stop`
  // （见 classroom-record.js#_api，两种动作共用一个根，故这里只给根）。
  CLASSROOM_RECORDING: (scheduleId) =>
    `/api/v1/classrooms/${encodeURIComponent(scheduleId || '')}/recording`,
  // 录制分片上传（三件套）：init → parts/{n} → complete
  UPLOAD_INIT: '/api/v1/uploads/init',
  UPLOAD_PART: (uploadId, partNumber) =>
    `/api/v1/uploads/${encodeURIComponent(uploadId || '')}/parts/${encodeURIComponent(String(partNumber == null ? '' : partNumber))}`,
  UPLOAD_COMPLETE: (uploadId) =>
    `/api/v1/uploads/${encodeURIComponent(uploadId || '')}/complete`,
  // 运营台（F8-01 监控 / F7-04 学情 / F7-05 对账 / F8-03 审核 / F8-05 联调），管理员专用
  // 按状态列课堂（运营台补课程名用）：schedule_id 是「排期~课次」复合键，审核/联调/
  // 对账各表只存这个键，展示层要靠它翻成「课程名 · 第N课次」，否则只能看到一串 UUID。
  // status 必填（后端 eq 精确匹配），可传 LIVE/PAUSED/READY/SCHEDULED/CLOSED。
  CLASSROOM_ADMIN_CLASSROOMS: '/api/v1/admin/classrooms/monitor',
  // 临时建课（B1）：POST 同路径，body = {courseName, teacherId, teacherName, students[], startTime, endTime, duration, tenantId}
  // 建出来是 SCHEDULED，必须有人点「进行中」才开课；不结算课时、不进学生「我的课堂」。
  CLASSROOM_ADMIN_CREATE: '/api/v1/admin/classrooms',
  // 临场加学员（B2）：直接写 membership + 出勤行（ABSENT），幂等跳过已存在的人。
  CLASSROOM_ADMIN_ADD_MEMBERS: (scheduleId) =>
    `/api/v1/admin/classrooms/${encodeURIComponent(scheduleId || '')}/members`,
  // 强制结束课堂：后端一直有，运营台 2026-11-19 才接线。
  CLASSROOM_ADMIN_END: (scheduleId) =>
    `/api/v1/admin/classrooms/${encodeURIComponent(scheduleId || '')}/end`,
  // 补发课时回流（2026-11-19）：只重发报文 + 版本 +1，不重算出勤（重算会覆盖人工调整）。
  // 用于「已 CLOSED 但 consumption_version=0 / actual_end 为空」这类收尾半截账。
  CLASSROOM_ADMIN_RESEND_CONSUMPTION: (scheduleId) =>
    `/api/v1/admin/classrooms/${encodeURIComponent(scheduleId || '')}/resend-consumption`,
  CLASSROOM_ADMIN_MONITOR_OVERVIEW: '/api/v1/admin/monitor/overview',
  CLASSROOM_ADMIN_MONITOR_ALERTS: '/api/v1/admin/monitor/alerts',
  CLASSROOM_ADMIN_MONITOR_METRICS: '/api/v1/admin/monitor/metrics',
  // 音视频性能采样（2026-12-06）：成员批量上报 + 管理员分页查询。
  // 路径贴齐 /api/v1/classrooms/ 与 /api/v1/admin/monitor/ 两个既有反代前缀。
  CLASSROOM_AV_METRIC_BATCH: '/api/v1/classrooms/av-metric/batch',
  CLASSROOM_ADMIN_MONITOR_AV_METRICS: '/api/v1/admin/monitor/av-metric/page',
  CLASSROOM_ADMIN_REPORT_LEARNING: '/api/v1/admin/reports/learning',
  // type: attendance | recordings，query（from/to）由调用方拼
  CLASSROOM_ADMIN_EXPORT: (type) =>
    `/api/v1/admin/exports/${encodeURIComponent(type || '')}`,
  CLASSROOM_ADMIN_RECONCILE_RUN: '/api/v1/admin/reconcile/run',
  CLASSROOM_ADMIN_RECONCILE_DIFFS: '/api/v1/admin/reconcile/diffs',
  CLASSROOM_ADMIN_RECONCILE_RESOLVE: (diffId) =>
    `/api/v1/admin/reconcile/diffs/${encodeURIComponent(diffId || '')}/resolve`,
  CLASSROOM_ADMIN_AUDIT_SUBMISSIONS: '/api/v1/admin/audit/submissions',
  CLASSROOM_ADMIN_AUDIT_SUBMISSION_FLAG: (submissionId) =>
    `/api/v1/admin/audit/submissions/${encodeURIComponent(submissionId || '')}/flag`,
  CLASSROOM_ADMIN_AUDIT_SUBMISSION_PASS: (submissionId) =>
    `/api/v1/admin/audit/submissions/${encodeURIComponent(submissionId || '')}/pass`,
  CLASSROOM_ADMIN_AUDIT_LOGS: '/api/v1/admin/audit/logs',
  CLASSROOM_ADMIN_AUDIT_CHAT_VIEW: (scheduleId) =>
    `/api/v1/admin/audit/chat/${encodeURIComponent(scheduleId || '')}/view`,
  CLASSROOM_ADMIN_CONTRACT_EVENTS: '/api/v1/admin/contract/events',
  CLASSROOM_ADMIN_CONTRACT_REPLAY: '/api/v1/admin/contract/replay',
  CLASSROOM_ADMIN_CONTRACT_RESYNC: '/api/v1/admin/contract/resync',

  // ── 运行日志浏览（logBrowser.html 专用）──────────────────────────────
  // 后端 LogController 的类级映射是 @RequestMapping("/api/v1/logs")，路径**必须**带 /v1：
  // axios 对以 / 开头的 url 会忽略 baseURL（utility_request.js），写成 /api/logs/*
  // 不会被自动补前缀，只会落到 nginx 的 location / → try_files → 404。
  LOGS_DATES: '/api/v1/logs/dates',
  LOGS_BY_DATE: (date, maxLines) =>
    `/api/v1/logs/date?date=${encodeURIComponent(date || '')}`
    + `&maxLines=${encodeURIComponent(String(maxLines == null ? 1000 : maxLines))}`,
  LOGS_TAIL: (lines) =>
    `/api/v1/logs/tail?lines=${encodeURIComponent(String(lines == null ? 200 : lines))}`,
  // level 允许空串（= 不过滤），keyword 允许空串；日期为空时后端按当天处理
  LOGS_SEARCH: (keyword, level, date, maxResults) =>
    `/api/v1/logs/search?keyword=${encodeURIComponent(keyword || '')}`
    + `&level=${encodeURIComponent(level || '')}`
    + `&date=${encodeURIComponent(date || '')}`
    + `&maxResults=${encodeURIComponent(String(maxResults == null ? 500 : maxResults))}`,

  // ── 课堂 App 安装包（系统配置 → 课堂 App 包管理，2026-11-26）──────────
  // 平台/租户管理员：list / upload / status / delete；教师/学生：available / platforms / download。
  // 归属（平台包 tenant_id=0 全租户可见、租户包仅本租户）由后端 AppPackageService 判定，
  // 前端不传 tenantId，避免被伪造。download 返回二进制流，不能用 window.request 解包。
  // 2026-12-09：delete 是物理删除（文件+记录），与 status 的软下架并列；删前由后端审计留痕。
  APP_PACKAGE_LIST: '/api/v1/app-package/list',
  APP_PACKAGE_AVAILABLE: '/api/v1/app-package/available',
  APP_PACKAGE_PLATFORMS: '/api/v1/app-package/platforms',
  APP_PACKAGE_UPLOAD: '/api/v1/app-package/upload',
  APP_PACKAGE_STATUS: '/api/v1/app-package/status',
  APP_PACKAGE_DELETE: '/api/v1/app-package/delete',
  APP_PACKAGE_DOWNLOAD: (id) => `/api/v1/app-package/download/${encodeURIComponent(id || '')}`,

  // 审计日志：操作类型 → 中文文案（唯一事实源在后端 AuditAction.label）。
  // 供 auditLog.js 的下拉/表格/详情展示中文；筛选参数仍传英文枚举名。
  AUDIT_LOG_ACTION_LABELS: '/api/v1/audit-logs/action-labels',

  // ── 智能客服 Agent 管理端（阶段4：Java 版 8093，经 nginx location ^~ /agent/ 反代）──
  // 与 /api/v1/agent/query/*（HMAC 内部只读问答）严格区分；前端只调下列管理端点。
  // 全部走 JWT；路径前缀 /agent 已在四处免登录白名单之外，不进 /api/v1。
  AGENT_CONFIG: '/agent/api/v1/agent/config',
  AGENT_CONFIG_UPDATE: '/agent/api/v1/agent/config/update',
  AGENT_CHANNELS: '/agent/api/v1/agent/channels',
  AGENT_CHANNELS_SAVE: '/agent/api/v1/agent/channels/save',
  AGENT_CONVERSATIONS: '/agent/api/v1/agent/conversations',
  AGENT_TICKETS: '/agent/api/v1/agent/tickets',
  AGENT_TICKET_TAKEOVER: (id) => `/agent/api/v1/agent/tickets/${encodeURIComponent(id || '')}/takeover`,
  AGENT_TICKET_REPLY: (id) => `/agent/api/v1/agent/tickets/${encodeURIComponent(id || '')}/reply`,
  AGENT_TICKET_CLOSE: (id) => `/agent/api/v1/agent/tickets/${encodeURIComponent(id || '')}/close`,
  AGENT_BINDINGS: '/agent/api/v1/agent/bindings',
  AGENT_BINDINGS_SUBMIT: '/agent/api/v1/agent/bindings/submit',
  AGENT_BINDINGS_AUDIT: '/agent/api/v1/agent/bindings/audit'
};

// ── 后端程序探测目标（「数据维护 → 后台信息」Tab 与平台端「后端信息」页共用）──
// 只放**契约数据**（key/label/url/prefix）；界面文案（desc/icon）由各页面自持——
// 两个页面的中文描述与图标口径本就不同，按"视图层可不一致"约定不作统一。
//
// prefix 是**载荷字段**而非展示字段：前端站点（Nginx / dev 代理）按它分流到 8081 / 8090。
// message-service 必须带 /message 前缀（→ /api/v1/message/system/info）才会被转到 8090；
// 若写成 booking 用的 /api/v1/system/info，会被当成 booking 接口转发走（历史上正是此类漏配）。
export const BACKEND_PROBES = [
  { key: 'booking', label: 'booking_api',     url: '/system/info',         prefix: '/api/v1' },
  { key: 'message', label: 'message-service', url: '/message/system/info', prefix: '/api/v1/message' }
];
