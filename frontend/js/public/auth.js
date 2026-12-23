/**
 * 认证相关 API（依赖 utility_request.js 提供的 window.request）
 */
(function () {
  if (typeof window.request === 'undefined') {
    console.error('auth.js 依赖 utility_request.js，请先引入 utility_request.js');
    return;
  }

  const request = window.request;

  // 存储统一走共享适配层 window.StorageAdapter.storage（接口 get/set/remove/clear）；
  // 调用方沿用浏览器 localStorage 语义（getItem/setItem/removeItem），此处做接口归一——
  // 适配器只暴露 get/set/remove/clear，故将其映射成 getItem/setItem/removeItem 供上层直接调用。
  // 桥接未加载时（如单测沙箱）回退到原生 localStorage（自带 getItem/setItem/removeItem），保证零回归。
  var _storageBackend = (typeof window !== 'undefined' && window.StorageAdapter && window.StorageAdapter.storage)
    ? window.StorageAdapter.storage
    : (typeof localStorage !== 'undefined' ? localStorage : null);
  var STORE = _storageBackend
    ? (typeof _storageBackend.getItem === 'function'
        ? _storageBackend
        : {
            getItem: function (k) { return _storageBackend.get(k); },
            setItem: function (k, v) { return _storageBackend.set(k, v); },
            removeItem: function (k) { return _storageBackend.remove(k); },
            clear: function () { return _storageBackend.clear(); },
            get: function (k) { return _storageBackend.get(k); },
            set: function (k, v) { return _storageBackend.set(k, v); },
            remove: function (k) { return _storageBackend.remove(k); }
          })
    : null;

  // 登录 API：参数应当放在 data 中
  function login(data) {
    // data: { account: 'xxx', password: 'yyy' }
    return request({
      url: '/auth/login',
      method: 'post',
      data: data,             // 参数传递方式正确
      customErrorMsg: false
    });
  }

  // 登出 API：refreshToken 作为 data 传递，符合一般 POST 格式
  function logout(refreshToken) {
    // 后端如要求 JSON 格式：{ refreshToken: ... }
    return request({
      url: '/auth/logout',
      method: 'post',
      data: { refreshToken: refreshToken } // 参数传递方式正确
    });
  }

  function kickUser(userId) {
    return request({ url: '/auth/kick/' + userId, method: 'delete' });
  }

  async function handleLogout() {
    // 【2026-11-05 复核修复 #6】先置「登出中」标志：若此时有并发的 token 刷新请求
    // 比登出接口更晚返回，utility_request.js 的刷新成功回调会检查该标志、不再把新
    // token 写回 localStorage，避免「已登出却残留有效凭证」。
    window.__LOGGING_OUT__ = true;
    // 注意：退出登录不应保留「返回点」。若在此处 saveLoginRedirect，会把退出前所在页
    // （落地页/工作台）存为下次登录后的跳转目标，导致重新登录反而跳回落地页而非角色工作台。
    const refreshToken = STORE.getItem('refreshToken');
    if (refreshToken) {
      try {
        await logout(refreshToken);
      } catch (e) {
        console.warn('登出接口调用失败，仍清除本地登录态', e);
      }
    }
    // 注意：不要直接 localStorage.clear()，否则会把刚存的 auth_redirect_info 也清掉
    STORE.removeItem('token');
    STORE.removeItem('refreshToken');
    STORE.removeItem('currentUser');
    STORE.removeItem('auth_menu_state');  // 常见菜单状态，按需扩展
    document.cookie = 'currentUser=;expires=Thu, 01 Jan 1970 00:00:01 GMT;path=/';
    // 回到登录页时保留租户链接参数：pageUrl 由 api.js 提供（自动附 tCode），
    // 缺失时降级为相对路径，保证不因 helper 未加载而跳转失败
    location.href = (typeof window.pageUrl === 'function') ? window.pageUrl('login.html') : './login.html';
  }
  
  /**
   * 保存当前用户会话信息到 localStorage 和 cookie
   * 
   * 功能说明：
   * 1. 将后端登录返回的用户信息（如 token、refreshToken、用户账号、角色、名称）分别存入 localStorage 和 cookie，方便前端各页面读取、自动登录、鉴权等场景使用。
   * 2. token/refreshToken 以独立字段存储，便于后续接口请求/刷新。
   * 3. 构造 currentUser（包含基本用户信息）分别存储在 localStorage 和 cookie（带有效期）。
   * 4. cookie 用于部分页面切换、tab/iframe 共享及部分后端读取场景，localStorage 便于前端多处读取和持久化存储。
   * 5. 写入 cookie 时，设置20小时有效期。
   * 6. 存储失败会有详细错误日志。
   *
   * @param {Object} user 登录返回的用户对象，结构包含 userId、account、name、role、token、refreshToken
   * @returns {Object} currentUser 当前活跃用户简要信息对象
   */

  function saveCurrentUserSession(user) {
    STORE.setItem('token', user.token);
    STORE.setItem('refreshToken', user.refreshToken);
    const currentUser = {
      userId: user.userId,
      account: user.account,
      name: user.name,
      role: user.role,
      token: user.token
    };
    // tenantCode 必须落盘：后端登录响应不返回该字段，若不补，
    // 后续 redirectToUserPage(user) 会拼出 'xxx.html?tCode=undefined'，
    // 目标页入口守卫因此把用户踢回登录页。
    let tCode = user.tenantCode || '';
    if (!tCode && typeof window.getUrlParam === 'function') tCode = window.getUrlParam('tCode') || '';
    if (!tCode) {
      try {
        const old = JSON.parse(STORE.getItem('currentUser') || 'null');
        tCode = (old && old.tenantCode) || '';
      } catch (e) { /* 旧值不可解析则忽略 */ }
    }
    if (tCode) currentUser.tenantCode = tCode;
    STORE.setItem('currentUser', JSON.stringify(currentUser));
    // 课堂配置是「按租户」下发的（enabled / apiBaseUrl 都取自当前租户的绑定记录），
    // 换账号或换租户登录后上一次会话的快照必然失效。这里连「已核对」标记一起清掉，
    // 让目标页面进站后重新向 /api/v1/eclassroom/config 核对一次（feature-flags.js 负责）。
    try {
      STORE.removeItem('eclassroomConfig');
      sessionStorage.removeItem('eclassroomConfigVerified');
      // 智能客服 Agent 开关同样按租户下发，换账号/换租户时连「已核对」标记一起清掉
      STORE.removeItem('agentConfig');
      sessionStorage.removeItem('agentConfigVerified');
    } catch (e) { /* ignore */ }
    try {
      const d = new Date();
      d.setTime(d.getTime() + 20 * 60 * 60 * 1000);
      document.cookie =
        'currentUser=' +
        encodeURIComponent(JSON.stringify(currentUser)) +
        ';expires=' +
        d.toUTCString() +
        ';path=/';
    } catch (e) {
      console.error('写入 cookie 失败', e);
    }
    return currentUser;
  }
  /**
   * cookie 与 localStorage 存储的差异、优缺点
   * 
   * 1. 存储位置与作用范围
   *   - cookie：会随着每个 HTTP 请求自动携带到服务器，可以被服务端读取和用于会话维持。单个域名下所有路径共享，支持设置过期时间与路径、域限制。
   *   - localStorage：仅存储在客户端浏览器，不会自动随请求发送到服务器，仅限同源页面 JS 访问，不能被服务器直接读取，作用于同源下所有标签页/窗口，除非主动清除。
   * 
   * 2. 大小限制
   *   - cookie：通常每个 cookie 最多 4KB，总数约 20 个（各浏览器略不同），有限制，主要用于小体积数据如 token/session id。
   *   - localStorage：通常 5MB 级别，远大于 cookie，适合存储大量本地数据、配置等。
   * 
   * 3. 生命周期
   *   - cookie：支持设置 expires/max-age，可持久、可会话级（如未设置则关闭浏览器失效）。
   *   - localStorage：持久性存储，除非主动清除或用户手动清空，否则刷新/重开浏览器仍在。
   * 
   * 4. 安全性
   *   - cookie：如未设置 HttpOnly，容易被 XSS 窃取。用于跨站有被 CSRF 利用的风险。可通过 Secure/HttpOnly/ SameSite 增加安全性。
   *   - localStorage：不能被服务器端直接访问，但同样易受 XSS 攻击（前端 JS 可读取）。不建议用于存敏感信息或长久 token。无法通过设置策略限制作用域。
   * 
   * 5. 其他特性
   *   - cookie：可通过响应头 Set-Cookie 控制，后端可读写，适合存放登录态、会话 id，适合和后端联动的场景。
   *   - localStorage：仅前端控制，轻便高效，适合存储 UI 状态、偏好、缓存数据等。
   * 
   * 【总结】
   *  - 存需与后端共享或做会话认证的信息时，优先用 cookie (结合 HttpOnly/Secure)。
   *  - 存仅前端自己用的数据时，优先用 localStorage（如主题色、临时草稿等）。
   *  - 二者都容易被 XSS 窃取，敏感数据应谨慎存储，配合 CSP、输入过滤等手段提安全。
   */

  async function authenticateUser(account, pwd, extraInfo) {

    // 2026-10-22 P1：登录风控字段（deviceId / emuFlag / challengeId / moveX / trackPoints / costMs）
    // 必须原样透传。这里刻意用 Object.assign 而不是逐字段白名单——
    // 白名单在下次加风控字段时会静默丢字段（服务端收不到 → 评分恒低 → 挑战永不触发，
    // 且两端都"看起来正常"，是最难发现的一类失效）。
    const loginInfo = Object.assign({}, extraInfo || {}, {
      account: account,
      password: pwd
    });
    try {
      const res = await login(loginInfo);
      // 后端业务失败（账号不存在 / 密码错误 / 账号冻结 / 未审核等）时，userService.login 仍用
      // Result.success(resultMap) 返回（外层 code=200），request 会把 data 原样返回，但 data 里没有 token。
      // 此时必须透传后端真实 message，绝不能用泛化的“未返回有效凭证”把它覆盖掉，否则前端只会看到这个报错。
      if (!res || !res.token) {
        const bizMsg = (res && (res.message || res.msg)) || '登录失败，未返回有效凭证';
        throw new Error(bizMsg);
      }
      //console .log("authenticateUser",res);
      var session = saveCurrentUserSession(res);
      if (res.eclassroom && typeof window.setEclassroomConfig === 'function') {
        window.setEclassroomConfig(res.eclassroom);
      }
      return session;
    } catch (err) {
      // 登录失败统一显示固定文案，防止账号枚举（P0.5 起后端已把两种失败合并成同一句，
      // 这里的 404 分支只是给旧后端兜底，保留不会有害）。
      // 其余错误（500 等）仍透传真实原因。err 是 axios error，status 在 err.response.status。
      if (err && err.response && err.response.status === 404) {
        throw '账号或密码不正确';
      }
      const msg =
        typeof err === 'string'
          ? err
          : err.bodyMsg || err.message || err.msg || '账号或密码错误，请重试';
      // ★ 2026-10-22 P1：业务错误对象必须原样抛给上层，不能先压成字符串。
      // 原因：code=1002（需要人机验证）不是"错误"，LoginGuard 要据此弹滑块；
      // 一旦在这里被 String 化，code 就丢了，滑块永远不会出现，
      // 用户只会看到一句"请完成安全验证"却无从完成。
      if (err && typeof err === 'object') {
        if (!err.bodyMsg) err.bodyMsg = msg;
        throw err;
      }
      throw msg;
    }
  }


   // 利用后端 "/account/exist" 检查账号是否已经存在
   // 该函数会对输入账号发起GET请求，返回Promise<boolean>
   async function checkAccountExists(registerAccount) {
     if (!registerAccount) return false; // 没有账号直接认为不存在（交给前面表单校验）
     try {
       const resp = await request({url:`${API_BASE_URL}/user/account/exist?account=${encodeURIComponent(registerAccount)}`});
     
       // 期望后端返回 { code: ..., data: true/false }
       return  resp ;//    !!(data && data.data === true);
     } catch (e) {
       // 网络或js异常视为未占用
     //   alert("连接后端失败，无法判断账号是否已存在,稍等再试");
       return false;
     }
   }
  window.login = login;
  window.logout = logout;
  window.kickUser = kickUser;
  window.handleLogout = handleLogout;
  window.authenticateUser = authenticateUser;
  window.checkAccountExists = checkAccountExists;
 
})();
//修改：course delete
//checkAccountExists