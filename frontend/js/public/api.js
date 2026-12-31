/* 跨源导航（前后端分离后默认同源）
 * platform_admin.html 与 admin.html 都是 dist 里的静态页，与业务端同一站点，
 * 因此默认取 location.origin（同源）。只有在把管理端单独部署到独立子域/端口时，
 * 才需要在页面里显式注入 window.ADMIN_ORIGIN / window.FRONTEND_ORIGIN。
 * 旧的默认值 'http://<hostname>:8081' / ':8080' 会在生产跳到不存在的端口，已废弃。 */
window.ADMIN_ORIGIN = window.ADMIN_ORIGIN || location.origin;
window.FRONTEND_ORIGIN = window.FRONTEND_ORIGIN || location.origin;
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
// API请求封装（简化JS请求，避免重复代码） 
    // 全局定义API服务器地址及端口号、根路径（可根据实际情况修改）
   
    // 可以使用 ES6 的 import 语法引用指定模块，如下：
  
    // 解释：import request from '@/utils/request'
    // 这句代码的作用是引入一个封装好的网络请求工具（request 实例），
    // 它一般基于 axios 或 fetch 做了统一的请求/响应拦截、错误处理等，
    // 用于项目中统一发起 HTTP 网络请求，便于接口复用和维护。
    // 注意：本环境如果没有支持 ES module 的 import 语法，
    // 可使用 require 或直接引用全局 request 对象。 
    // '@/utils/request' 的含义：
    // 这是一个路径别名（@ 通常被配置为 src 目录），/utils/request 指的是 src/utils/request.js 文件。
    // 此文件通常封装了 axios（或 fetch）的实例，进行了全局的请求与响应拦截、token处理、错误统一提示等。
    // 作用是让项目统一导入并复用标准的 HTTP 请求工具，减少重复代码，方便维护和统一错误处理。
    // 前端其他模块可以通过 import request from '@/utils/request' 便捷地引用它。


    //读取application.properties的server.host内容

    // 后端地址。**默认留空 = 与前端同源**（前端页面由 Spring Boot 一并托管，这是本项目部署方式）。
    //
    // 为什么不再写死 host:port：
    //   utility_request.js 在本文件之前加载，那时 window.API_BASE_URL 还是空串，
    //   于是 axios 实例的 baseURL=''（走同源）；而本文件算出的却是绝对地址 http://localhost:8081。
    //   两者不一致 → 后端一旦换端口，用 API_BASE_URL 拼接的请求（如 /course/template/page）
    //   会打向旧端口，相对路径的请求（如 /user/page）却正常，表现为"一半接口好、一半接口坏"，
    //   且现象会随页面切换而变，极难排查。改为同源后两处恒等。
    //
    // 前后端分离部署时，只需填入 host/port（任一非空即按 host:port 拼接，行为同原逻辑）。
    const API_SERVER_HOST = '';
    const API_SERVER_PORT = '';
    const API_BASE_PATH = '';
    //'/api/v1';

    // API 完整前缀
    const API_BASE_URL = (API_SERVER_HOST || API_SERVER_PORT)
      ? `${API_SERVER_HOST}:${API_SERVER_PORT}${API_BASE_PATH}`
      : API_BASE_PATH;
    window.API_BASE_URL = API_BASE_URL;
    let courseList = [];       // 课程列表
    let scheduleObject=null;       // 排期
    let scheduleList =[];
    let bookingList=[];
    let currentCourseId=null;
    let selectedScheuleId = null;

    let userId = "";
    let userRole =  "";
    let userInfo = {};

      // 获取用户时区（关键）
      const userTimeZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
      InitUserInfo(); 
      

  // 在公共入口（如 main.js / public/init）初始化一次 --为了处理动态加载的内容，使用 MutationObserver 监听 DOM 变化
  const mo = new MutationObserver(mutations => {
    let needApply = false;
    for (const m of mutations) {
      if (m.addedNodes.length) { needApply = true; break; }
    }
    if (needApply) {
      mo.disconnect();               // 防递归：替换文本本身也触发 mutation
      try {
        // 行业术语替换是**可选增强**：classroom.html / classroom-prep.html 等页面
        // 不引 js/public/termsFunction.js，裸调 applyTerms() 会 ReferenceError；
        // 更糟的是异常会跳过 observe()，让这个 MutationObserver 永久停摆。
        // 其余调用方（course-detail.js 的 applyTermsSafe 等）也都是同样的 typeof 守卫。
        if (typeof window.applyTerms === 'function') window.applyTerms();
      } catch (e) {
        console.warn('[api] applyTerms 执行失败，已忽略', e);
      } finally {
        observe();                   // 无论术语库在不在、抛不抛错，都要重新挂上
      }
    }
  });

    function observe() { mo.observe(document.body, { childList: true, subtree: true }); }
    observe(); 

      
   function InitUserInfo() {
       userInfo= getCurrentUserInfo();
      if(userInfo == null || typeof userInfo === 'undefined') { 
          document.cookie = 'currentUser=;expires=Thu, 01 Jan 1970 00:00:01 GMT;path=/';
          // 判断是否是当前页面
          // 检查当前页面是否为登录页，如果不是则重定向到首页
          // 用于防止未登录用户强行访问需要权限的页面
          // 若 URL 带 ?tCode= 则一并带入登录页，使登录页按该租户预填/锁定
          // 保持在登录页时不做跳转；否则带着当前 tCode 回登录页（tCode 由 pageUrl 自动附加）
          // 公开落地页（师资展示页等免登录页）不做登录跳转：未登录正是这类页面的正常状态。
          // 否则本文件在顶层「加载即执行」的 InitUserInfo() 会把 landing 直接踢回登录页。
          const isPublicPage = !!window.__PUBLIC_LANDING__ || !!window.__PUBLIC_PAGE__;
          if (!isPublicPage && !window.location.pathname.endsWith('login.html')) {
            window.location.href = pageUrl('login.html');
          }
          } else  { 
        userId = userInfo.userId;
        userRole = userInfo.role; 
        }
    }
 
//按照传入的条件，检索用户列表，eg：const conditionJson = { role: 'teacher' };
//TBD条件：公司、分部、管理员
async function fetchUserList(conditionJson) {
  const URL = `${API_BASE_URL}/user/${conditionJson.role}/list`; 
    try { 
      // 语法分析：使用ES6的await等待fetch请求，URL通过模板字符串拼接。配置对象包含：
      // method: 请求方法为'GET'
      // headers: 指定内容类型为'application/json'
      // credentials: 'include'用于携带cookie以实现跨域认证
      // 使用封装的request方法改写
      const res = await request({
        url: URL,
        method: "get",
        data: {}, // 没有请求体
        // 可选：如果request已经统一处理token/cookie，则无需额外添加headers
      });
      // 假设后端返回数据结构 { code: 200, data: [...] }
      return res  || [];
    } catch (e) {
      alert(e.message + "网络错误，无法获取数据");
      return [];
    }
  }

  async function  getUserNameById(teacherId) {
    // 入参保护：空值/undefined/非字符串直接返回 n/a，避免拼出 /user/name/ 或 /user/name/undefined
    // 触发后端 NoResourceFoundException: No static resource user/name.
    if (!teacherId || typeof teacherId !== 'string' || !teacherId.trim()) {
      return "n/a";
    }
    // 去除可能的尾随空白/点号，防止 /user/name/abc. 被当作静态资源
    const safeId = teacherId.trim().replace(/[.\s]+$/, '');
    if (!safeId) return "n/a";

    try {
      // 用request改写（相对路径，由 baseURL 自动拼接前缀）
      const res = await request({
        url: `/user/name/${encodeURIComponent(safeId)}`,
        method: "get"
      });
      // request 拦截器在 code===200 时已剥皮，返回 res.data（即 String 名称）
      return res || "n/a";
    } catch (e) {
      console.error("getUserNameById:", e);
      return "n/a";
    }
  }
  
/**
 * 获取Token（修复STORE解析逻辑）
 */

function getToken() {
  const currentUserStr = STORE.getItem('currentUser');
  if (!currentUserStr) {
      alert('未登录，请重新登录');
      // 修正：旧版跳 '/login'（该页面并不存在）且丢失 tCode；统一走登录页并带上租户编码
      window.location.href = pageUrl('login.html');
      return '';
  }
  const currentUser = JSON.parse(currentUserStr);
  return currentUser.token || '';
}

function  getCurrentUserInfo() { 
const userStr = STORE.getItem('currentUser');
  if(userStr)
     return  JSON.parse(userStr);
    else return null;
}
 
 // 页面跳转函数（根据用户角色）
 // 关键修复：登录成功后，优先读取 auth_redirect_info（来自 401 或 logout）跳转回原页面；
 //         没有 redirect 时，才按角色跳默认页（admin/teacher/student）。
 function redirectToUserPage(user) {
   console.groupCollapsed(
     '%c[AuthRedirect] redirectToUserPage 触发（登录成功后的跳转决策）',
     'color:#fff;background:#7c3aed;padding:2px 6px;border-radius:3px;'
   );
/*
   // 1. 优先消费登录 redirect（一次性读取，读完即删）
   let redirectUrl = null;
   if (typeof window.consumeLoginRedirect === 'function') {
     redirectUrl = window.consumeLoginRedirect();
   } else {
     console.warn('[AuthRedirect] 1. window.consumeLoginRedirect 不存在（utility_request.js 未加载？）');
   }

   if (redirectUrl) {
     undefined;
     console.groupEnd();
     // 不 window.location.href：用 assign 更可读
     setTimeout(() => {
       window.location.assign(redirectUrl);
     }, 100);
     return;
   }

   console.groupEnd();
*/
  if(user && user.role){
  // 根据角色跳转对应页面
  // 统一用 pageUrl 拼接：自动携带 tCode，避免 ?tCode=undefined / 写死 default 两类丢失
  switch(user.role) {
     case 'platform_admin': // 平台管理员
      window.location.href = pageUrl('platform_admin.html', null, true, user); // resolveTenantCode 对平台账号恒返回 platform
      break;
    case 'admin':
      window.location.href = pageUrl('admin.html', null, true, user);
      break;
    case 'teacher':
      window.location.href = pageUrl('teacher.html', null, false, user);
      break;
    case 'student':
      window.location.href = pageUrl('student.html', null, false, user);
      break;
    default:
      alert('未知用户身份，请联系管理员1');
      resetLoginForm();
      window.location.href = pageUrl('login.html', null, false, user);
  } 
} else {
    alert('未知用户身份，请联系管理员2');
      // 判断当前页面是否为index.html
      const isIndexPage = window.location.pathname.endsWith('login.html') || window.location.pathname === '/' || window.location.pathname === '';
     if(isIndexPage ) resetLoginForm(); 
      else 
      window.location.href = pageUrl('login.html', null, false, user);
}
}

  // 这里假设token是JWT，尝试判断是否过期
  function isJwtExpired(token) {
    if (!token) return true;
    const parts = token.split('.');
    if (parts.length !== 3) return false; // 不一定是JWT，视实际情况而定
    try {
      const payload = JSON.parse(atob(parts[1]));
      if (payload.exp) {
        const now = Math.floor(Date.now() / 1000);
        return now > payload.exp;
      }
    } catch (e) {
      // 解码失败，忽略
    }
    return false; // 没有exp就当未过期
  }

 function autoLoginCheck() {
  const userStr = STORE.getItem('currentUser');
  if (!userStr) {
    return null;
  }
  let userInfo;
  try {
    userInfo = JSON.parse(userStr);
  } catch (e) {
    STORE.removeItem('currentUser');
    STORE.removeItem('token');
    STORE.removeItem('refreshToken');
    return;
  }

  // 2026-11-20 N10 B1：取值顺序对调 —— 优先 localStorage.token（刷新会更新它），
  // currentUser.token 只是登录那一刻的快照。原先反过来，导致刷新后这里仍读到旧值。
  const token = STORE.getItem('token') || userInfo.token;
  if (!token || !userInfo.role) {
    STORE.removeItem('currentUser');
    STORE.removeItem('token');
    STORE.removeItem('refreshToken');
    return;
  } 

  // 2026-11-20 N10 A1：token 过期不再在这里清态。
  // 过期只代表 access 需要换票，不代表团话结束 —— 原先这个分支会把 refreshToken 一起清掉并
  // 直接返回 null（调用方随即跳登录页），于是 refresh token 一次都没被用上，
  // 表现为「发生过一次刷新之后，每次重载页面都要重新登录」。
  // 现在照常返回 userInfo：首个接口请求拿到 401 → utility_request 的 refreshAndReplay
  // 换票并重放；换票失败（refresh 也过期 / 被踢 / 被冻结）才由那里的 forceLogout 统一清态跳登录。
  // 原则：登录态由服务端裁决，前端不凭本地 exp 单方面判定会话结束。

  // 课堂配置兜底补拉：仅在「没有缓存」且「本标签页还没跟后端核对过」时发一次。
  // 已核对过的情况由 feature-flags.js 的 applyMenuVisibility() 负责
  // （它会在核对前先显示入口，避免同步竞态把菜单永久隐藏），这里不再重复请求。
  var _cfgVerified = false;
  try {
    _cfgVerified = typeof window.hasClassroomConfigVerified === 'function'
      && window.hasClassroomConfigVerified();
  } catch (e) { /* ignore */ }

  if (STORE.getItem('token') && !STORE.getItem('eclassroomConfig') && !_cfgVerified) {
    var _EP = (window.ApiPaths && window.ApiPaths.ENDPOINTS) || {};
    if (_EP.ECLASSROOM_CONFIG) {
      request({ url: _EP.ECLASSROOM_CONFIG, method: 'get' })
      .then(function (data) {
        if (data && typeof window.setEclassroomConfig === 'function') {
          window.setEclassroomConfig(data);
        }
      })
      .catch(function (e) { /* ignore - non-critical */ });
    }
  }

  // 智能客服 Agent 配置兜底补拉（同课堂口径：缓存为空且本标签页未核对过才发一次）
  var _agentVerified = false;
  try {
    _agentVerified = typeof window.hasAgentConfigVerified === 'function'
      && window.hasAgentConfigVerified();
  } catch (e) { /* ignore */ }
  if (STORE.getItem('token') && !STORE.getItem('agentConfig') && !_agentVerified) {
    var _AEP = (window.ApiPaths && window.ApiPaths.ENDPOINTS) || {};
    if (_AEP.AGENT_CONFIG) {
      request({ url: _AEP.AGENT_CONFIG, method: 'get', customLoading: false, customErrorMsg: false })
      .then(function (data) {
        if (data && typeof window.setAgentConfig === 'function') {
          window.setAgentConfig(data);
        }
      })
      .catch(function (e) { /* ignore - non-critical */ });
    }
  }

  return userInfo;
 }

 function autoLoginCheck1() {
  // 读取本地 STORE 保存的用户信息
  const userStr = STORE.getItem('currentUser');
  if (!userStr) {
    window.location.href = pageUrl('login.html'); // tCode 由 pageUrl 自动附加
    return;
  }
  //let userInfo;
    try {
      userInfo = JSON.parse(userStr);
    } catch (e) {
      STORE.removeItem('currentUser');
      window.location.href = pageUrl('login.html'); // tCode 由 pageUrl 自动附加
      return; 
    if (!userInfo || !userInfo.token) {
      // 信息不全，清理，停留
      STORE.removeItem('currentUser');
      window.location.href = pageUrl('login.html'); // tCode 由 pageUrl 自动附加
      return;
    }
  } 
  
  // 这里假设token是JWT，尝试判断是否过期
  function isJwtExpired(token) {
    if (!token) return true;
    const parts = token.split('.');
    if (parts.length !== 3) return false; // 不一定是JWT，视实际情况而定
    try {
      const payload = JSON.parse(atob(parts[1]));
      if (payload.exp) {
        const now = Math.floor(Date.now() / 1000);
        return now > payload.exp;
      }
    } catch (e) {
      // 解码失败，忽略
        return false; // 没有exp就当未过期
  }
  

  // 检查token是否过期
  if (isJwtExpired(userInfo.token)) {
    STORE.removeItem('currentUser');
    // 清除Cookie
    document.cookie = 'currentUser=;expires=Thu, 01 Jan 1970 00:00:01 GMT;path=/';
    alert('登录状态已过期，请重新登录');
    window.location.href = pageUrl('login.html');
    return;
  } 
  const loginInfo = {
         account:userInfo.account,
         password: userInfo.password,
         tenantCode: userInfo.tenantCode,
         role: userInfo.role,
         token: userInfo.token
      };

  // 调用后端接口验证token有效性（推荐，防止本地token无效）
  request({
    url: `${API_BASE_URL}/auth/login`,
    method: 'POST' ,
    data: loginInfo
  })
  .then(data => {
    // 由于这里request返回的是已解析的data，无需response.json()
    // 如果验证通过，根据用户角色跳转到对应主页
     {
      const role = data.role || userInfo.role;
      // 按角色跳转
       if (role === 'platform_admin') {
        window.location.href = pageUrl('platform_admin.html', null, true, { role: role });
      } else
      if (role === 'admin') {
        window.location.href = pageUrl('admin.html', null, true, { role: role });
      } else if (role === 'teacher') {
        window.location.href = pageUrl('teacher.html', null, false, { role: role });
      } else if (role === 'student') {
        window.location.href = pageUrl('student.html', null, false, { role: role });
      }
    } /*else if (data && data.code === 401) {
      // 失效处理
      STORE.removeItem('currentUser');
      document.cookie = 'currentUser=;expires=Thu, 01 Jan 1970 00:00:01 GMT;path=/';
      alert('登录状态已过期，请重新登录');
    } else if (data && data.code === 403) {
      // token已过期或服务端不认，清理并跳转
      STORE.removeItem('currentUser');
      document.cookie = 'currentUser=;expires=Thu, 01 Jan 1970 00:00:01 GMT;path=/';
      alert('403登录状态已过期，请重新登录');
      window.location.href = pageUrl('login.html');
      throw new Error('未登录或登录已失效');
    }*/
  })
  .catch(err => {
    // 自动登录错误（如网络），这里一般保守处理不跳转
    console.error('自动登录校验异常:', err);
  });
} };

   // 计算日期 dateTimeStr 对应的 weekday（1=周一, 2=周二,...,7=周日），可用于调试辅助
   function getWeekdayFromDateTime(dateTimeStr) {
    // dateTimeStr 形如 'yyyy-MM-dd HH:mm:ss' 或 'yyyy-MM-dd'
    if (!dateTimeStr) return "";
    let datePart = dateTimeStr.split(" ")[0];
    // 规避 new Date('yyyy-MM-dd') 的 UTC/时区偏移（会少一天）：委托共享领域层 parseLocalDate 按年/月/日构造本地 Date
    let d = (window.DatetimeDomain && window.DatetimeDomain.parseLocalDate(datePart)) || new Date(datePart);
    // JS getDay(): 0=Sunday, 1=Monday,...6=Saturday
    //let jsDay = d.getDay();
    //let cursorWeek = jsDay === 0 ? 7 : jsDay; // 1=Monday,...7=Sunday 
    // 获取浏览器当前的文化区域设置
    function getBrowserLocale() {
      // 获取首选语言环境，形如 "zh-CN"、"en-US" 等
      if (navigator.languages && navigator.languages.length > 0) {
        return navigator.languages[0];
      }
      return navigator.language || navigator.userLanguage || "en-US";
    }
  
    // 利用Intl.DateTimeFormat获得浏览器当前语言下的星期名称
    function getWeekdayNameInBrowserLang(dateObj) { 
      if (!(dateObj instanceof Date)) return "";
      // 使用浏览器语言
      const locale = getBrowserLocale();
      try {
        // 'weekday' 选项设置为 'long' 表示全名
        // 修正：将日期对象加1天，防止获取的星期提前一天
        const correctedDate = new Date(dateObj.getTime() + 0 * 60 * 60 * 1000);
        const wkd = new Intl.DateTimeFormat(locale, { weekday: 'long' }).format(correctedDate);

        return  wkd;
      } catch (e) {
        // 兼容错误时返回中文，或英文
        const fallbackNames = ["Sunday","Monday","Tuesday","Wednesday","Thursday","Friday","Saturday"];
        // getDay: 0=Sunday~6
        return fallbackNames[dateObj.getDay()];
      }
    }

    return getWeekdayNameInBrowserLang(d);
}

// INSERT_YOUR_CODE

  /**
   * 更换密码接口，调用后端API完成用户密码修改
   * @param {string} userId   目标用户Id
   * @param {string} newPwd   新密码
   * @param {string} [oldPwd] 原密码。**本人改密时必填**（后端 P0-2 已补原密码校验）；
   *                         管理员代管重置他人密码时省略。
   * @returns {Promise<object>} API返回数据
   */
  async function changePasswordAPI(userId, newPwd, oldPwd) {
   // if (!getToken()) throw new Error('用户未登录');
    try {
     
       const res = await request({
        url: '/user/account/changePassword',
        method: "post",
        params: {
          userId: userId,
          password: newPwd,
          // 本人改密才带；为 undefined 时 axios 会自动略过该参数，不会污染管理员重置请求
          oldPassword: oldPwd
        }, 
      });
      return res;
    } catch (e) {
      console.error("changePasswordAPI:",e);
      throw e;
    }
  }

  /**
   * 绑定到界面：弹出修改密码窗口，用户输入旧密码和新密码并提交
   */
  function showChangePasswordDialog() {
    // 简单的prompt实现；可替换为更友好的UI弹窗
    // 原密码不能省：后端 P0-2 起本人改密必须校验原密码，
    // 只问新密码等于"登录后即可改密"，token 一旦被窃取账号就彻底失守。
    const oldPwd = window.prompt('请输入当前密码:');
    if (oldPwd === null) return;
    const newPwd = window.prompt('请输入新密码:');
    if (!newPwd) return;
    if (oldPwd === newPwd) { toastMsg('新密码不能与原密码相同', 'error'); return; }

    changePasswordAPI(userId, newPwd, oldPwd)
      .then((data) => {
        toastMsg((data && data.message) || '密码修改成功', 'success');
        // 可选：修改密码成功后自动登出
        // handleLogout();
      })
      .catch((err) => {
        toastMsg((err && (err.bodyMsg || err.message)) || '密码修改失败', 'error');
      });
  }



  // —— 微信绑定状态与解绑（web 端）——
  // Web 端拿不到 wx.login() 的 code，所以只能「查状态 + 解绑」；绑定动作在小程序侧完成。
  // auto_register（微信直接注册）的账号后端会拒绝解绑并回 400，这里原样展示后端文案。
  async function getWechatBindStatus() {
    try {
      // 与 changePasswordAPI 保持一致：用本文件的 request 封装 + 相对路径
      const res = await request({ url: '/auth/wechat-status', method: 'get' });
      return { bound: !!(res && res.bound), bindSource: (res && res.bindSource) || '' };
    } catch (e) {
      return { bound: false, bindSource: '', error: true };
    }
  }

  async function doUnbindWechat() {
    try {
      await request({ url: '/auth/unbind-wechat', method: 'post' });
      return { ok: true, msg: '' };
    } catch (e) {
      return { ok: false, msg: (e && (e.bodyMsg || e.message)) || '解绑失败' };
    }
  }

  async function showWechatBindDialog() {
    const st = await getWechatBindStatus();
    const tip = st.error
      ? '（查询失败，请稍后重试）'
      : (st.bound
          ? (st.bindSource === 'auto_register'
              ? '已绑定：该账号由微信直接注册，解绑后将无法登录，如需解绑请先设置登录密码。'
              : '已绑定：下次在小程序中可免输入直接进入。')
          : '未绑定：请到微信小程序中登录时勾选「允许微信登录」。');
    const canUnbind = st.bound && st.bindSource !== 'auto_register';
    const box = document.createElement('div');
    box.style.cssText = 'position:fixed;left:0;top:0;right:0;bottom:0;background:rgba(0,0,0,.35);z-index:2000;display:flex;align-items:center;justify-content:center;';
    const card = document.createElement('div');
    card.style.cssText = 'background:#fff;border-radius:8px;padding:20px;width:380px;max-width:90vw;';
    card.innerHTML =
      '<h3 style="margin:0 0 12px;font-size:16px;">微信绑定</h3>' +
      '<div style="font-size:14px;color:#555;line-height:1.6;">' + String(tip).replace(/</g, '&lt;') + '</div>' +
      '<div style="margin-top:18px;text-align:right;">' +
      '<button class="btn btn-gray" data-act="wx-close" style="margin-right:8px;">关闭</button>' +
      (canUnbind ? '<button class="btn btn-danger" data-act="wx-unbind">解绑微信</button>' : '') +
      '</div>';
    box.appendChild(card);
    document.body.appendChild(box);
    box.addEventListener('click', async function(e) {
      const act = e.target && e.target.getAttribute && e.target.getAttribute('data-act');
      if (act === 'wx-close' || e.target === box) { document.body.removeChild(box); return; }
      if (act === 'wx-unbind') {
        const r = await doUnbindWechat();
        if (r.ok) {
          document.body.removeChild(box);
          toastMsg('已解绑', 'success');
        } else {
          toastMsg(r.msg || '解绑失败', 'error');
        }
      }
    });
  }

  function addChangePasswordButton(){
    // 找到一个合适的容器插入按钮（例如头部或用户菜单），此处假设有id="user-menu"
  let menu = document.getElementById('user-name');
  // 创建二级菜单，绑定到"user-name"元素旁作为触发点，点击出现下拉菜单
  // 确保菜单只创建一次
  if (!document.getElementById('custom-user-dropdown')) {
    // 创建下拉菜单容器
    const dropdown = document.createElement('div');
    dropdown.id = 'custom-user-dropdown';
    dropdown.style.position = 'absolute';
    dropdown.style.minWidth = '120px';
    dropdown.style.background = '#fff';
    dropdown.style.border = '1px solid #eee';
    dropdown.style.boxShadow = '0 2px 8px rgba(0,0,0,0.15)';
    dropdown.style.display = 'none';
    dropdown.style.zIndex = 1000;
    dropdown.style.fontSize = '14px';

    // 菜单项 - 修改密码
    const changePwdItem = document.createElement('div');
    changePwdItem.textContent = '修改密码';
    changePwdItem.style.padding = '10px 16px';
    changePwdItem.style.cursor = 'pointer';
    changePwdItem.onmouseover = function() { changePwdItem.style.background = "#f5f5f5"; };
    changePwdItem.onmouseout = function() { changePwdItem.style.background = "#fff"; };
    changePwdItem.onclick = function(e) {
      e.stopPropagation();
      dropdown.style.display = 'none';
      showChangePasswordDialog();
    };
    dropdown.appendChild(changePwdItem);


    // 菜单项 - 微信绑定（状态查看 + 解绑）
    // Web 端没有 wx.login()，无法发起绑定；能做的是查看绑定状态与解绑（解绑后小程序侧需重新绑定）。
    const wxBindItem = document.createElement('div');
    wxBindItem.textContent = '微信绑定';
    wxBindItem.style.padding = '10px 16px';
    wxBindItem.style.cursor = 'pointer';
    wxBindItem.onmouseover = function() { wxBindItem.style.background = "#f5f5f5"; };
    wxBindItem.onmouseout = function() { wxBindItem.style.background = "#fff"; };
    wxBindItem.onclick = function(e) {
      e.stopPropagation();
      dropdown.style.display = 'none';
      showWechatBindDialog();
    };
    dropdown.appendChild(wxBindItem);

    // 菜单项 - 退出登录
    const logoutItem = document.createElement('div');
    logoutItem.textContent = '退出登录';
    logoutItem.style.padding = '10px 16px';
    logoutItem.style.cursor = 'pointer';
    logoutItem.onmouseover = function() { logoutItem.style.background = "#f5f5f5"; };
    logoutItem.onmouseout = function() { logoutItem.style.background = "#fff"; };
    logoutItem.onclick = function(e) {
      e.stopPropagation();
      dropdown.style.display = 'none';
      if (typeof window.handleLogout === 'function') {
        window.handleLogout();
      } else if (window.parent && window.parent.logout) {
        window.parent.logout();
      }
    };
    dropdown.appendChild(logoutItem);

    document.body.appendChild(dropdown);

    // 触发器: user-name 元素
    if (menu) {
      menu.style.cursor = 'pointer'; 
        menu.style.textDecoration = 'underline';  
 
      menu.onclick = function(event) {
        event.stopPropagation();
        // 计算位置
        const rect = menu.getBoundingClientRect();
        dropdown.style.left = (rect.left + window.scrollX) + "px";
        dropdown.style.top = (rect.bottom + window.scrollY + 3) + "px";
        dropdown.style.display = (dropdown.style.display === "none" ? "block" : "none");
      };
      // menu鼠标悬浮时变色可选增加 underline
      menu.onmouseover = function() { menu.style.fontWeight = 'bold'; }
      menu.onmouseout = function() { menu.style.fontWeight = 'normal'; }
 
    }

    // 点击页面其他地方自动收起菜单
    document.addEventListener('click', function() {
      dropdown.style.display = 'none';
    });
    dropdown.addEventListener('click', function(e){
      e.stopPropagation(); // 防止点击菜单本身也触发隐藏
    });
  }
  /*if (menu) {
      const btn = document.createElement('button');
      btn.textContent = '修改密码';
      btn.style.marginLeft = '16px';
      btn.onclick = showChangePasswordDialog;
      menu.appendChild(btn);
      } 
*/
      
  }


  
/** HTML 转义，防止数据中的尖括号破坏页面结构 */
function escapeHtml(str) {
  if (str == null) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/** 统一轻提示：优先项目 ui-kit 的 mfToast，其次 student 端 uiToast，最后降级原生 alert。
 *  用于把 S2b/S2c 等对话框的 alert 收敛到 S8 建立的 toast 基建，避免重复弹窗样式。 */
function toastMsg(msg, type) {
  if (typeof window.mfToast === 'function') { window.mfToast(msg, type); return; }
  if (typeof window.uiToast === 'function') { window.uiToast(msg, type); return; }
  if (type === 'error' || type === 'danger') { console.warn('[toastMsg]', msg); }
  alert(msg);
}

/** 属性值转义（用于 input value="..." / href="..." 等） */
function escapeAttr(str) {
  return escapeHtml(str);
}

// 租户状态（sys_tenant.status）→ 文案。后端是**数字码**：1=正常 2=停用 3=退租。
// 收敛说明：此前 platform-admin-tenant.js 与 admin-tenant-info.js 各写一份同名函数，
// 且兜底语义已经漂移——前者 null→''，后者 null→'未知'。现统一到本处唯一实现。
// 兜底取 '未知'：租户列表/详情里把 null 渲染成空白，会被误读成"数据缺失"。
// 两个页面都在本文件之后加载（platform_admin.html / admin.html），故可直接取用。
function tenantStatusText(s) {
  if (s === 1) return '正常';
  if (s === 2) return '停用';
  if (s === 3) return '退租';
  return s == null ? '未知' : '' + s;
}

// 数据脱敏（手机号/邮箱）：委托共享领域层（shared/domain/mask.js，经 P0 构建桥接挂到 window.MaskDomain），
// Web 端不再保留本地副本，保持单一事实来源。算法以 shared 为权威，改算法只改那边。
function maskPhone(phone) {
  return window.MaskDomain.maskPhone(phone);
}
function maskEmail(email) {
  return window.MaskDomain.maskEmail(email);
}


    function goBack() {
      // 优先返回来源页，没有则回到管理首页
      const from = new URLSearchParams(window.location.search).get('from');
    if (from) {
      // 来源地址已经带齐参数时直接回跳
      window.location.href = from;
    } else if (document.referrer) {
      window.history.back();
    } else {
      window.location.href = pageUrl('admin.html', null, true);
    }
    }

  // ============================================================
  // 入口登录态守卫（tenantCode / 角色一致性校验）
  // 适用：受保护页面（admin/teacher/student/platform_admin/booking）onload 最前面调用
  // 触发强制登录的三种不匹配：
  //   1) URL 携带的 tCode 与本地保存的上次登录 tenantCode 不一致
  //   2) 登录角色与 tenantCode 不匹配
  //        - platform_admin 必须对应 'platform'
  //        - 租户角色(admin/teacher/student) 的 tenantCode 必须非空且不等于 'platform'
  //   3) 当前页面要求的角色与上次登录角色不一致
  // 注意：index.html 内联脚本已声明 const PLATFORM_TENANT_CODE，classic 脚本共享同一全局词法环境，
  //       此处禁止再用同名 const，故直接以字面量 'platform' 表示平台租户编码。
  // ============================================================

  /** 读取 URL 查询参数（去空格，异常兜底返回空串） */
  function getUrlParam(name) {
    try {
      const params = new URLSearchParams(window.location.search);
      const v = params.get(name);
      return v && v.trim() ? v.trim() : '';
    } catch (e) {
      return '';
    }
  }

  // ============================================================
  // 租户编码（tCode）保持 —— 所有页面跳转必须走下面的 helper，禁止手写 '?tCode=' + x
  //
  // 背景：URL 携带 ?tCode=xxx 表示「租户专属链接」。一旦某次跳转忘了带它，目标页
  //       的 guardEntryPage 会发现「URL 无 tCode / 与本地 tenantCode 不一致」而踢回登录页，
  //       表现为「登录后闪一下又回到登录页」的跳转死循环。
  //
  // 优先级：平台账号恒 platform > 当前 URL 的 tCode > 传入用户的 tenantCode
  //         > 本地登录态的 tenantCode > ''（拿不到线索时不附加 tCode 参数）
  //
  // 为什么兜底不回填 'default'：登录页 index.html 一见 tCode 就会隐藏/锁定租户输入框
  // （applyTenantCodeRule），把「让用户自己填租户编码」的普通入口变成写死的 default 入口。
  // ============================================================

  /** 求「本次跳转应当携带的租户编码」 */
  function resolveTenantCode(user) {
    // 平台管理员跨租户，不属于任何租户，恒为 platform（与守卫 isRoleTenantCodeMatch 一致）
    const role = (user && user.role) || ((getCurrentUserInfo() || {}).role);
    if (role === 'platform_admin') return 'platform';

    const urlCode = getUrlParam('tCode');
    if (urlCode) return urlCode;

    if (user && user.tenantCode) return user.tenantCode;

    const local = getCurrentUserInfo();
    if (local && local.tenantCode) return local.tenantCode;

    return '';
  }

  /**
   * 拼带 tCode 的页面地址
   * @param {string} file        目标页文件名，如 'admin.html'
   * @param {object|string} [extra] 额外参数（对象或 query 串），如 { scdid: 'S1' } / 'sid=u1'
   * @param {boolean} [absolute]  true = 拼 FRONTEND_ORIGIN 绝对地址（跨子域部署管理端时使用）
   * @param {object} [user]     当前用户对象，用于推断租户编码（可选，缺省时按 URL/本地登录态推断）
   * @returns {string} 形如 './admin.html?tCode=xxx' 的地址
   */
  function pageUrl(file, extra, absolute, user) {
    const params = new URLSearchParams();
    if (typeof extra === 'string') {
      try {
        new URLSearchParams(extra.replace(/^\?/, '')).forEach((v, k) => params.set(k, v));
      } catch (e) { /* 非法 query 忽略 */ }
    } else if (extra && typeof extra === 'object') {
      Object.keys(extra).forEach((k) => {
        const v = extra[k];
        if (v !== undefined && v !== null && String(v) !== '') params.set(k, String(v));
      });
    }
    // tCode 放在最后：保证存在且不会被 extra 里的同名参数冲掉；
    // 解析不出租户时（''）不附加该参数，保持原有「无租户链接」的行为
    const tCode = resolveTenantCode(user);
    if (tCode) params.set('tCode', tCode);
    const base = absolute ? (window.FRONTEND_ORIGIN + '/' + file) : ('./' + file);
    return params.toString() ? base + '?' + params.toString() : base;
  }

  window.resolveTenantCode = resolveTenantCode;
  window.pageUrl = pageUrl;

  // ============================================================
  // 课堂深链构造器（唯一实现）
  //
  // 为什么放在 api.js 而不是独立文件：classroom-app/scripts/sync.js 的 PUBLIC_JS
  // 白名单第一项就是 api.js —— local 模式（打包上真机）里 student/teacher/admin/
  // classroom-ops 四个宿主页都能无条件拿到它，加载顺序天然正确，且不需要在任何
  // HTML 里加 script 标签。新文件若漏进白名单，会表现为「浏览器和 server 模式全好、
  // 真机全空指针」，这是最难在上线前发现的那类事故。
  //
  // 不变式：
  //   href()         恒相对 './x.html?...' → 结构性不出壳（不依赖任何环境检测）
  //   shareUrl()     恒绝对字符串，无有效基址返回 ''（fail-closed，绝不降级相对）
  //   shareUrlSafe() 返回 { url, insecure } → 落库/外发通道必须用它并检查 insecure
  //   签名里没有 role；参数白名单化，role/token/tenantId/userId 一律丢弃
  //
  // ⚠️ 本段必须整体位于 IIFE 内：api.js 是扁平脚本，顶层已有多条 const/let，
  //    新增顶层声明一旦与同页其他文件的 var/function 撞名，就是解析期 SyntaxError，
  //    整个 api.js 一个函数都不注册、全站 40+ 文件一起失效。
  //    反向同样禁止：不许把整个 api.js 包进 IIFE（其全局函数被 40+ 文件直接调用）。
  // ============================================================
  // [CLS-LINK-BEGIN] 课堂深链构造器 —— 本区间必须整体位于 IIFE 内
  (function () {
    'use strict';

    var TARGET = {
      classroom: 'classroom.html',
      prep: 'classroom-prep.html',
      replay: 'replay.html',
      // 课堂 App 的统一入口页（网页侧独有，不与 frontend 任何页面同路径）。
      // ★ 为什么不是 index.html：classroom-app/www 与 frontend 有 6 个同名页
      //   （classroom.html / classroom-prep.html / index.html / login.html /
      //    student.html / teacher.html）。同源同根部署时 /index.html 命中 frontend
      //   站点首页，深链参数会被丢掉；只有 www 独有的路径才能确定由 App 承接。
      entry: 'launch.html'
    };
    // 深链路径必须是根目录下单段 *.html（由 messages-inbox.js 的 safeJumpUrl 与
    // shared/domain/message.js 的白名单反推：多段路径会让「进入课堂」按钮渲染不出来）
    var SEG_RE = /^[A-Za-z0-9_-]+\.html$/;
    // 公开站点基址：只接受 http(s) + host[:port]，不含 path、不含 ..
    var HOST_RE = /^https?:\/\/[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::\d{2,5})?$/;
    var WEAK_RE = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\]|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/i;
    var KEY_RE = /^[A-Za-z0-9_-]{4,64}(~\d{1,2})?$/;   // 第 2 课次起为 <id>~N

    /** 目标页文件名；含 '/' 一律判非法，不产出坏链接 */
    function fileOf(spec) {
      var f = TARGET[(spec && spec.target) || 'classroom'];
      return (f && SEG_RE.test(f)) ? f : '';
    }

    /** 排期/课次键校验：实测库内 schedule_id 全为 32 位 hex，另有 <id>~N 形态 */
    function keyOf(spec) {
      var k = String((spec && spec.key) == null ? '' : spec.key).trim();
      return KEY_RE.test(k) ? k : '';
    }

    /** 参数白名单：只放行展示元数据（客户端传参不可信）；不含 tCode —— 由 pageUrl 统一附加 */
    function paramsOf(spec) {
      var s = spec || {}, p = { scheduleId: keyOf(s) };
      if (s.mode) p.mode = s.mode;
      if (s.src) p.src = s.src;
      if (s.intent) p.intent = s.intent;
      var m = s.meta || {};
      ['start', 'end', 'state', 'idx', 'total'].forEach(function (k) {
        if (m[k] !== undefined && m[k] !== null && String(m[k]) !== '') p[k] = m[k];
      });
      return p;
    }

    /** 站内相对地址：跑在 https 还是 capacitor:// 都留在当前 WebView 内 */
    function href(spec) {
      var file = fileOf(spec), key = keyOf(spec);
      if (!file || !key) return '';
      var params = paramsOf(spec);
      if (typeof pageUrl === 'function') return pageUrl(file, params);   // 同作用域；tCode 由它附加
      // 兜底：pageUrl 异常时手拼，保持同域同路径语义
      var qs = Object.keys(params).map(function (k) {
        return encodeURIComponent(k) + '=' + encodeURIComponent(String(params[k]));
      }).join('&');
      var tCode = (typeof resolveTenantCode === 'function') ? resolveTenantCode() : '';
      if (tCode) qs += (qs ? '&' : '') + 'tCode=' + encodeURIComponent(tCode);
      return './' + file + (qs ? '?' + qs : '');
    }

    /** 唯一对外基址。无效候选（空 / 非 http(s) / 含 path / capacitor:）跳过，继续下一段 */
    function publicWebOrigin() {
      var cands = [window.PUBLIC_WEB_ORIGIN,
                   (window.APP_CONFIG || {}).publicWebOrigin,
                   window.FRONTEND_ORIGIN,
                   (window.location || {}).origin];
      for (var i = 0; i < cands.length; i++) {
        var s = String(cands[i] == null ? '' : cands[i]).trim().replace(/\/+$/, '');
        if (!s || /^capacitor:/i.test(s) || !HOST_RE.test(s)) continue;
        return s;
      }
      return '';
    }

    /** insecure = 三条件取或：目标非 https / 目标为 localhost·回环·私网 / 来源页自身非 https */
    function isInsecure(origin) {
      if (!/^https:\/\//i.test(origin)) return true;
      if (WEAK_RE.test(origin)) return true;
      var selfOrigin = String((window.location || {}).origin || '');
      return !!(selfOrigin && !/^https:\/\//i.test(selfOrigin));
    }

    /** 内部唯一构造：无基址 → { url:'', insecure:false }（绝不降级为相对路径） */
    function buildShare(spec) {
      var rel = href(spec);
      if (!rel) return { url: '', insecure: false };
      var origin = publicWebOrigin();
      if (!origin) return { url: '', insecure: false };
      return { url: origin + '/' + rel.replace(/^\.\//, ''), insecure: isInsecure(origin) };
    }

    /** 可分享绝对地址（字符串）。仅限即时 UI：渲染到页面、写进只读 input 让用户手动复制 */
    function shareUrl(spec) { return buildShare(spec).url; }

    /** 落库/外发专用：payload、通知正文必须用这个并检查 insecure */
    function shareUrlSafe(spec) { return buildShare(spec); }

    /** 站内跳转：只用于「本页去哪」 */
    function open(spec) {
      var h = href(spec);
      if (h) window.location.href = h;
      return h;
    }

    /** 仅控制「用 App 打开」类按钮显隐，不参与 href/shareUrl 构造 */
    function isInApp() {
      if (window.APP_CONFIG) return true;
      if (window.Capacitor && typeof window.Capacitor.isNativePlatform === 'function'
          && window.Capacitor.isNativePlatform()) return true;
      return /^capacitor:/i.test(String((window.location || {}).protocol || ''));
    }

    function enabled() {
      return (typeof window.hasClassroom === 'function') ? !!window.hasClassroom() : true;
    }

    /** 回放（录制列表页）是唯一合法出壳例外：App 内用系统浏览器打开绝对地址 */
    function openReplay(key) {
      var spec = { target: 'replay', key: key }, rel = href(spec);
      if (!rel) return Promise.resolve({ ok: false, reason: 'no-key', url: '' });
      if (!isInApp()) {
        window.location.href = rel;
        return Promise.resolve({ ok: true, mode: 'same-origin', url: rel });
      }
      var share = buildShare(spec);
      if (!share.url) {   // 未注入公开基址：留在壳内，不开空白页
        window.location.href = rel;
        return Promise.resolve({ ok: true, mode: 'in-app-relative', url: rel, degraded: true, reason: 'no-public-origin' });
      }
      var B = (window.Capacitor && window.Capacitor.Plugins && window.Capacitor.Plugins.Browser) || null;
      var viaWindowOpen = function (why) {
        try { window.open(share.url, '_blank'); } catch (e) { window.location.href = rel; }
        return { ok: true, mode: 'window-open', url: share.url, insecure: share.insecure, degraded: true, reason: why };
      };
      if (B && typeof B.open === 'function') {
        try {
          var p = B.open({ url: share.url });
          if (p && typeof p.then === 'function') {
            return p.then(
              function () { return { ok: true, mode: 'browser-plugin', url: share.url, insecure: share.insecure }; },
              function (e) { return viaWindowOpen('browser-open-failed:' + ((e && e.message) || e)); }
            );
          }
          return Promise.resolve({ ok: true, mode: 'browser-plugin', url: share.url, insecure: share.insecure });
        } catch (e) { return Promise.resolve(viaWindowOpen('browser-open-threw')); }
      }
      return Promise.resolve(viaWindowOpen('browser-plugin-absent'));
    }

    /** 兼容解析：裸号 / 裸复合键 / 旧相对 / 旧绝对 / 新 https 深链 */
    function parse(raw) {
      var out = { key: '', target: 'classroom', tCode: '', error: '' };
      var s = String(raw == null ? '' : raw).trim().replace(/^[<"'\s]+|[>"'\s]+$/g, '');
      if (!s) { out.error = '请先粘贴课堂链接或输入课堂号'; return out; }
      if (!(/^[a-z][a-z0-9+.-]*:/i.test(s) || s.indexOf('?') >= 0 || s.indexOf('#') >= 0)) {
        out.key = s;   // 裸号 / 裸复合键
      } else {
        s = s.replace(/[\r\n\t ]/g, '');   // 兼容 IM 折行；key/tCode 本身不含空白
        var q = {}, qi = s.indexOf('?');
        if (qi >= 0) {
          s.slice(qi + 1).split('#')[0].split('&').forEach(function (pair) {
            if (!pair) return;
            var i = pair.indexOf('='), k = i < 0 ? pair : pair.slice(0, i), v = i < 0 ? '' : pair.slice(i + 1);
            try { q[decodeURIComponent(k)] = decodeURIComponent(v); } catch (e) { q[k] = v; }
          });
        }
        out.key = q.scheduleId || q.sid || q.classroomId || '';
        out.tCode = q.tCode || q.tenantCode || '';
        if (q.intent === 'prep' || /classroom-prep\.html/i.test(s)) out.target = 'prep';
        if (!out.key) { out.error = '这条链接里没有课堂号（缺 scheduleId 参数），请向老师要完整链接'; return out; }
      }
      if (!KEY_RE.test(out.key)) {
        out.key = '';
        out.error = '课堂号格式不对：应为 32 位左右的字母数字（多课次形如 xxx~2）';
      }
      return out;
    }

    /**
     * 唯一全局入口，替代 4 处重复定义；HTML 的 onclick="enterClassroom(...)" 零改动
     * 走课堂 App 的统一入口页 launch.html（intent=classroom），由它按登录态决定
     * 进课堂、课前准备还是先登录回跳——与 App 内「我的课堂」分流逻辑一致。
     */
    function enterClassroom(key) {
      if (!key) { alert('缺少排期信息'); return; }
      if (!href({ target: 'entry', key: key, intent: 'classroom' })) { alert('课堂号非法或页面脚本异常，请刷新页面重试'); return; }
      open({ target: 'entry', key: key, intent: 'classroom' });
    }

    window.ClassroomLink = {
      href: href,
      shareUrl: shareUrl,
      shareUrlSafe: shareUrlSafe,
      open: open,
      openReplay: openReplay,
      parse: parse,
      isInApp: isInApp,
      enabled: enabled,
      publicWebOrigin: publicWebOrigin
    };
    window.enterClassroom = enterClassroom;
    window.openReplayPage = function (key) { return openReplay(key); };
  })();
  // [CLS-LINK-END]

  /**
   * 校验「角色 ↔ 租户编码」是否匹配
   *
   * ★ 这不是可删的冗余，是「方案 B」的纵深防线（2026-10-24 明确定案）：
   *   platform 只作登录标识词与展示锚点，**永不作为经营租户**。
   *   后端已在两处硬拦（UserService.isReservedTenantCode 挡注册、
   *   authController 挡"platform + 非 platform_admin"的登录），
   *   这里再守一次的价值是：即便 token 已经泄漏/旧 token 尚未过期，
   *   带着 tenantCode=platform 的租户角色也进不了 admin.html。
   *
   * ⚠️ 禁止为了"让 platform 当租户、进 admin.html 管自己人"而放开这个判断。
   *   那条路要同时拆掉：本函数 + 小程序 core/auth.js 的同名实现 + 两个页面的
   *   guardEntryPage，并且会让 tenantId=0 的"查全量"语义漏进租户控制台。
   *   完整取舍见 doc-develop/02-架构与设计/技术方案-保留字platform的租户语义.md
   *   平台若需要租户态功能，正解是另开一个普通随机码的"内部机构"租户。
   */
  function isRoleTenantCodeMatch(role, tenantCode) {
    if (role === 'platform_admin') {
      return tenantCode === 'platform';
    }
    // 租户端角色：tenantCode 必须非空且不能是 platform
    return !!tenantCode && tenantCode !== 'platform';
  }

  /** 强制跳登录页：清理本地登录态，并按需携带 ?tCode= 参数（作为登录页预填/锁定的租户编码） */
  function forceEntryLogin(urlTCode) {
    STORE.removeItem('token');
    STORE.removeItem('refreshToken');
    STORE.removeItem('currentUser');
    document.cookie = 'currentUser=;expires=Thu, 01 Jan 1970 00:00:01 GMT;path=/';
    // tCode 优先取 URL 上的租户链接参数，其次才回填 urlTCode；两处都没有时 pageUrl 会兜 default
    window.location.href = urlTCode
      ? pageUrl('login.html', { tCode: urlTCode })
      : pageUrl('login.html');
  }

  /**
   * 入口守卫
   * @param {string} [requiredRole] 当前页面要求的角色
   *        platform_admin.html -> 'platform_admin'；admin.html -> 'admin'；
   *        teacher.html -> 'teacher'；student.html -> 'student'；
   *        booking.html 为多角色路由页，可不传（仅做会话/租户一致性校验）
   * @returns {boolean} true=放行；false=已触发强制登录跳转
   */
  function guardEntryPage(requiredRole) {
    const urlTCode = getUrlParam('tCode');
    const localUser = getCurrentUserInfo(); // 可能返回 null

    // 1) 完全无登录态 → 强制登录
    if (!localUser || !localUser.token || !localUser.role) {
      forceEntryLogin(urlTCode);
      return false;
    }

    // 2) 角色与 tenantCode 必须匹配
    if (!isRoleTenantCodeMatch(localUser.role, localUser.tenantCode)) {
      forceEntryLogin(urlTCode);
      return false;
    }

    // 3) URL 携带 tCode 时，必须与本地保存的上次登录 tenantCode 一致（换了租户需重新登录）
    if (urlTCode && urlTCode !== localUser.tenantCode) {
      forceEntryLogin(urlTCode);
      return false;
    }

    // 4) 当前页面要求的角色必须与上一次登录角色一致
    if (requiredRole && requiredRole !== localUser.role) {
      forceEntryLogin(urlTCode);
      return false;
    }

    return true;
  }

  // ============================================================
  // 本人自助修改资料（2026-10-27）：POST /user/self/info 改自己，GET /user/self 拉解密资料预填。
  // 硬锁：userId/tenantId/status/role/password 由后端按 Token 派生或忽略，前端只发可编辑字段。
  // ============================================================

  /** 拉取本人资料（解密后），用于「修改个人信息」对话框预填。返回含 account/name/phone/email/学员·教师专属字段，无 password。 */
  async function getSelfProfileAPI() {
    try {
      const res = await request({ url: '/user/self', method: 'get' });
      return res || null;
    } catch (e) {
      console.error('getSelfProfileAPI:', e);
      throw e;
    }
  }

  /** 本人自助修改资料：account/name/phone/email + 学员·教师专属字段。后端按 Token 取 userId，请求体的 userId/status/role/password 一律忽略。 */
  async function updateSelfInfoAPI(payload) {
    try {
      const res = await request({ url: '/user/self/info', method: 'post', data: payload });
      return res;
    } catch (e) {
      console.error('updateSelfInfoAPI:', e);
      throw e;
    }
  }

  /**
   * 师资图片的存储上限（字符数）。
   *
   * 依据：sys_user.qualification 是 TEXT（**65535 字节**），且线上 sql_mode 含
   * STRICT_TRANS_TABLES —— 超长不是截断而是直接 1406 Data too long 报错，
   * 表现为「点了保存没反应 / 后端 500」。Base64 是纯 ASCII（1 字符=1 字节），
   * 所以字符数即字节数；留 5KB 余量给别的字段与未来加列，取 60000。
   */
  var QUAL_MAX_CHARS = 60000;

  /**
   * 把库里的旧值规范化成可直接喂给 `<img src>` 的 dataURL。
   *
   * 历史数据有三种形态：新版 dataURL、裸 Base64（老录入方式的产物）、
   * 以及可能的脏值（空格/换行/HTTP 链接）。只有前两种能当图片显示，
   * 其余一律当「未上传」，避免弹出一张永远裂开的图。
   */
  function normalizeQualImage(raw) {
    var v = String(raw == null ? '' : raw).trim();
    if (!v) return '';
    if (/^data:image\/[a-z0-9.+-]+;base64,/i.test(v)) return v;
    // 裸 Base64：只认 A-Za-z0-9+/= ，且长度确实像图片（>64）才处理
    if (/^[A-Za-z0-9+/=\r\n]{64,}$/.test(v)) {
      var b = v.replace(/\s+/g, '');
      var mime = b.indexOf('iVBORw0KGgo') === 0 ? 'image/png'
        : (b.indexOf('R0lGOD') === 0 ? 'image/gif'
          : (b.indexOf('UklGR') === 0 ? 'image/webp' : 'image/jpeg'));
      return 'data:' + mime + ';base64,' + b;
    }
    return '';
  }

  /**
   * 选图 → 压缩 → dataURL（保证 `.length <= maxChars`）。
   *
   * 两段策略：
   *  1) 原图 Base64 已经够小 → 原样透传（不重编码，不损失清晰度）；
   *  2) 否则用 canvas 按 `maxDim` 等比缩放 + JPEG 质量压缩，逐轮降质（0.82→0.45）
   *     再降尺寸（×0.75），最多 8 轮；仍超限就直接拒绝，绝不把超长串发上去。
   *
   * 白底填充是必须的：PNG 透明资质图转 JPEG 时透明区会变纯黑，证件看起来像糊了。
   * @param {File} file
   * @param {number} maxChars
   * @returns {Promise<string>} dataURL
   */
  function shrinkQualImage(file, maxChars) {
    return new Promise(function (resolve, reject) {
      if (!file) { resolve(''); return; }
      if (!/^image\//i.test(file.type || '')) {
        reject(new Error('请选择图片文件（JPG / PNG 等）'));
        return;
      }
      var reader = new FileReader();
      reader.onerror = function () { reject(new Error('读取图片失败，请重试')); };
      reader.onload = function () {
        var src = String(reader.result || '');
        if (!src) { reject(new Error('读取图片失败，请重试')); return; }
        // 已经够小且是位图 → 直接透传，避免二次压缩糊掉证件文字
        if (src.length <= maxChars && /^data:image\/(jpeg|jpg|png|webp|gif)[;,]/i.test(src)) {
          resolve(src);
          return;
        }
        var img = new Image();
        img.onerror = function () { reject(new Error('图片已损坏或格式不支持')); };
        img.onload = function () {
          var maxDim = 1024, quality = 0.82;
          for (var round = 0; round < 8; round++) {
            var w = img.naturalWidth || img.width, h = img.naturalHeight || img.height;
            if (!w || !h) { reject(new Error('图片尺寸异常')); return; }
            var scale = Math.min(1, maxDim / Math.max(w, h));
            var cw = Math.max(1, Math.round(w * scale));
            var ch = Math.max(1, Math.round(h * scale));
            var cv = document.createElement('canvas');
            cv.width = cw; cv.height = ch;
            var ctx = cv.getContext('2d');
            ctx.fillStyle = '#ffffff';
            ctx.fillRect(0, 0, cw, ch);
            ctx.drawImage(img, 0, 0, cw, ch);
            var out = cv.toDataURL('image/jpeg', quality);
            if (out.length <= maxChars) { resolve(out); return; }
            if (quality > 0.45) { quality = Math.max(0.45, quality - 0.12); }
            else { maxDim = Math.round(maxDim * 0.75); quality = 0.7; }
          }
          reject(new Error('图片压缩后仍超出存储上限，请换一张更小的图'));
        };
        img.src = src;
      };
      reader.readAsDataURL(file);
    });
  }

  /**
   * 弹出「修改个人信息」对话框（学生/教师共用，后端 /user/self/info）。
   * 硬锁：userId/tenantId/status/role/password 由后端按 Token 派生或忽略，前端只发可编辑字段。
   * @param {Function} [onSaved] 保存成功后回调（用于重渲染当前页个人中心）
   */
  async function showEditProfileDialog(onSaved) {
    const u = (typeof getCurrentUserInfo === 'function') ? getCurrentUserInfo() : null;
    if (!u || !u.userId) { toastMsg('未登录，请重新登录', 'error'); return; }
    const role = u.role;

    let profile;
    try {
      profile = await getSelfProfileAPI();
    } catch (e) {
      toastMsg((e && (e.bodyMsg || e.message)) || '获取资料失败', 'error');
      return;
    }
    if (!profile) { toastMsg('未获取到资料', 'error'); return; }

    const escFn = (typeof escapeHtml === 'function') ? escapeHtml : function (s) { return s == null ? '' : String(s); };
    const val = function (s) { return s == null ? '' : String(s); };
    const inCss = 'width:100%;box-sizing:border-box;padding:8px 10px;border:1px solid #ddd;border-radius:6px;font-size:14px;';
    const rowCss = 'margin-bottom:12px;';
    const lblCss = 'display:block;font-size:13px;color:#555;margin-bottom:4px;';
    // 资质图片：对话框里的"当前值"就是这段 dataURL，选图后原地替换，保存时整体提交
    let qualDataUrl = normalizeQualImage(profile.qualification);

    // 角色相关字段
    let extraHtml = '';
    if (role === 'student') {
      const lvOpts = ['入门', '进阶', '中级', '高级', '精通'].map(function (o) {
        return '<option value="' + o + '"' + (profile.languageLevel === o ? ' selected' : '') + '>' + o + '</option>';
      }).join('');
      extraHtml =
        '<div style="' + rowCss + '"><label style="' + lblCss + '">学习目标</label>' +
        '<textarea id="ep-learnGoal" rows="2" style="' + inCss + '">' + escFn(val(profile.learnGoal)) + '</textarea></div>' +
        '<div style="' + rowCss + '"><label style="' + lblCss + '">语言水平</label>' +
        '<select id="ep-languageLevel" style="' + inCss + '">' + lvOpts + '</select></div>';
    } else if (role === 'teacher') {
      const ltOpts = ['英语', '日语', '韩语', '法语', '德语', '西班牙语'].map(function (o) {
        return '<option value="' + o + '"' + (profile.languageType === o ? ' selected' : '') + '>' + o + '</option>';
      }).join('');
      extraHtml =
        '<div style="' + rowCss + '"><label style="' + lblCss + '">授课语言</label>' +
        '<select id="ep-languageType" style="' + inCss + '">' + ltOpts + '</select></div>' +
        // 资质图片（2026-11-30 改）：不再让教师往文本框里粘 Base64，
        // 改为「选择图片文件 → 预览 → 前端压缩 → Base64 提交」。
        // 后端契约不变（仍是 user.qualification 这个 String，/user/self/info 原样接收）。
        '<div style="' + rowCss + '"><label style="' + lblCss + '">资质图片</label>' +
        '<div style="display:flex;gap:12px;align-items:flex-start;">' +
        '<div id="ep-qual-thumb" style="width:104px;height:78px;flex:0 0 auto;border:1px dashed #ccc;border-radius:6px;' +
        'background:#fafafa;overflow:hidden;display:flex;align-items:center;justify-content:center;"></div>' +
        '<div style="display:flex;flex-direction:column;gap:6px;">' +
        '<button type="button" class="btn btn-gray" data-act="ep-qual-pick">选择图片</button>' +
        '<button type="button" class="btn btn-gray" data-act="ep-qual-clear">移除</button>' +
        '</div></div>' +
        '<div id="ep-qual-tip" style="font-size:12px;color:#999;line-height:1.6;margin-top:6px;">' +
        '支持 JPG / PNG，选择后自动压缩上传</div>' +
        '<input type="file" id="ep-qual-file" accept="image/*" style="display:none"/>' +
        '</div>';
    }

    const box = document.createElement('div');
    box.style.cssText = 'position:fixed;left:0;top:0;right:0;bottom:0;background:rgba(0,0,0,.35);z-index:2000;display:flex;align-items:center;justify-content:center;';
    const card = document.createElement('div');
    card.style.cssText = 'background:#fff;border-radius:8px;padding:20px;width:440px;max-width:92vw;max-height:88vh;overflow:auto;';
    card.innerHTML =
      '<h3 style="margin:0 0 6px;font-size:16px;">修改个人信息</h3>' +
      '<div style="font-size:12px;color:#e67e22;line-height:1.5;margin-bottom:14px;">账号为登录名，修改后请牢记新账号（下次登录使用）。' +
      'userId / 租户 / 状态 / 角色 / 密码不可修改。</div>' +
      '<div style="' + rowCss + '"><label style="' + lblCss + '">账号</label><input id="ep-account" value="' + escFn(val(profile.account)) + '" style="' + inCss + '"/></div>' +
      '<div style="' + rowCss + '"><label style="' + lblCss + '">姓名</label><input id="ep-name" value="' + escFn(val(profile.name)) + '" style="' + inCss + '"/></div>' +
      '<div style="' + rowCss + '"><label style="' + lblCss + '">手机号</label><input id="ep-phone" value="' + escFn(val(profile.phone)) + '" style="' + inCss + '"/></div>' +
      '<div style="' + rowCss + '"><label style="' + lblCss + '">邮箱</label><input id="ep-email" value="' + escFn(val(profile.email)) + '" style="' + inCss + '"/></div>' +
      extraHtml +
      '<div style="margin-top:18px;text-align:right;">' +
      '<button class="btn btn-gray" data-act="ep-cancel" style="margin-right:8px;">取消</button>' +
      '<button class="btn btn-primary" data-act="ep-save">保存</button>' +
      '</div>';
    box.appendChild(card);
    document.body.appendChild(box);

    // ---------- 资质图片：预览 / 选图 / 移除（仅教师角色有这些节点） ----------
    let qualBusy = false;
    const qualTipDefault = '支持 JPG / PNG，选择后自动压缩上传';

    /** 按当前 qualDataUrl 刷新缩略图；空值显示「未上传」 */
    function renderQualThumb() {
      const thumb = document.getElementById('ep-qual-thumb');
      if (!thumb) return;
      thumb.innerHTML = '';
      if (!qualDataUrl) {
        const empty = document.createElement('span');
        empty.style.cssText = 'font-size:12px;color:#999;';
        empty.textContent = '未上传';
        thumb.appendChild(empty);
        return;
      }
      const img = document.createElement('img');
      img.src = qualDataUrl;
      img.alt = '资质图片';
      img.style.cssText = 'width:100%;height:100%;object-fit:cover;display:block;';
      thumb.appendChild(img);
    }

    function setQualTip(text, isErr) {
      const tip = document.getElementById('ep-qual-tip');
      if (!tip) return;
      tip.textContent = text;
      tip.style.color = isErr ? '#c0392b' : '#999';
    }

    if (document.getElementById('ep-qual-thumb')) {
      renderQualThumb();
      if (qualDataUrl) setQualTip('当前已上传约 ' + Math.round(qualDataUrl.length / 1024) + ' KB，可重新选择或移除', false);
      const qualFileEl = document.getElementById('ep-qual-file');
      if (qualFileEl) {
        qualFileEl.addEventListener('change', async function () {
          const file = (this.files && this.files[0]) || null;
          if (!file) return;
          qualBusy = true;
          setQualTip('正在处理图片…', false);
          try {
            const out = await shrinkQualImage(file, QUAL_MAX_CHARS);
            qualDataUrl = out;
            renderQualThumb();
            setQualTip('已选择：' + file.name + '（压缩后约 ' + Math.round(out.length / 1024) + ' KB）', false);
          } catch (err) {
            setQualTip((err && err.message) || '图片处理失败，请换一张', true);
          } finally {
            qualBusy = false;
            this.value = '';   // 清空才能重复选择同一张图
          }
        });
      }
    }

    box.addEventListener('click', async function (e) {
      const act = e.target && e.target.getAttribute && e.target.getAttribute('data-act');
      if (act === 'ep-cancel' || e.target === box) { document.body.removeChild(box); return; }
      if (act === 'ep-qual-pick') {
        const f = document.getElementById('ep-qual-file');
        if (f && !qualBusy) f.click();
        return;
      }
      if (act === 'ep-qual-clear') {
        qualDataUrl = '';
        renderQualThumb();
        setQualTip(qualTipDefault, false);
        return;
      }
      if (act === 'ep-save') {
        const payload = {
          account: document.getElementById('ep-account').value.trim(),
          name: document.getElementById('ep-name').value.trim(),
          phone: document.getElementById('ep-phone').value.trim(),
          email: document.getElementById('ep-email').value.trim()
        };
        if (role === 'student') {
          payload.learnGoal = document.getElementById('ep-learnGoal').value;
          payload.languageLevel = document.getElementById('ep-languageLevel').value;
        } else if (role === 'teacher') {
          payload.languageType = document.getElementById('ep-languageType').value;
          payload.qualification = qualDataUrl;
        }
        if (!payload.account) { toastMsg('账号不能为空', 'error'); return; }
        if (!payload.phone && !payload.email) { toastMsg('手机号和邮箱至少填写一项', 'error'); return; }
        if (role === 'teacher') {
          if (qualBusy) { toastMsg('图片仍在处理中，请稍候再保存', 'error'); return; }
          if (payload.qualification && payload.qualification.length > QUAL_MAX_CHARS) {
            toastMsg('资质图片过大，请重新选择', 'error');
            return;
          }
        }

        const saveBtn = e.target;
        saveBtn.disabled = true;
        try {
          await updateSelfInfoAPI(payload);
          // 写回本地会话（不含 password/status/role 等不可变字段）
          const cur = (typeof getCurrentUserInfo === 'function') ? getCurrentUserInfo() : {};
          cur.account = payload.account;
          cur.name = payload.name;
          cur.phone = payload.phone;
          cur.email = payload.email;
          if (role === 'student') { cur.learnGoal = payload.learnGoal; cur.languageLevel = payload.languageLevel; }
          if (role === 'teacher') { cur.languageType = payload.languageType; cur.qualification = payload.qualification; }
          if (typeof STORE !== 'undefined' && STORE.setItem) {
            STORE.setItem('currentUser', JSON.stringify(cur));
          }
          document.body.removeChild(box);
          toastMsg('修改成功', 'success');
          if (typeof onSaved === 'function') onSaved();
        } catch (err) {
          saveBtn.disabled = false;
          toastMsg((err && (err.bodyMsg || err.message)) || '修改失败', 'error');
        }
      }
    });
  }

  // 在页面全局导出
  window.guardEntryPage = guardEntryPage;
  window.getUrlParam = getUrlParam;
  window.changePasswordAPI = changePasswordAPI;
  window.showChangePasswordDialog = showChangePasswordDialog;
  window.getSelfProfileAPI = getSelfProfileAPI;
  window.updateSelfInfoAPI = updateSelfInfoAPI;
  window.showEditProfileDialog = showEditProfileDialog;
  window.addChangePasswordButton = addChangePasswordButton;
  window.redirectToUserPage = redirectToUserPage;
  // ============================================================
  // ClassroomAPI — classroom-service 接口封装
  //
  // 调用约定：首参 apiBaseUrl 可为 null/'' （同源走 nginx 代理）
  //   或绝对地址（直连 classroom-service，如 'https://classroom.example.com'）
  //   apiBaseUrl 来自 getClassroomApiBaseUrl()（登录时存入 localStorage）
  // ============================================================

  /**
   * 课堂请求 URL 拼接的**唯一入口**（2026-11-13 修「作业上传 404」）。
   *
   * 两套路径约定在这里汇合，直接相加必然出错：
   *  - base = eclassroom config 的 apiBaseUrl，语义是 classroom-service 的 API 根，
   *          形如 {@code http://host:8092/api/v1}（**已经含版本前缀**）；
   *          也可能是空串（同源代理，此时路径必须自带 /api/v1）。
   *  - path = apiPaths.js 的端点常量，按全项目约定自带 {@code /api/v1}；
   *          但 ClassroomAPI 内部用的是裸路径 {@code /classrooms/...}。
   *
   * 所以 base 以 /api/v1 结尾、path 又以 /api/v1 开头时要去掉后者那段前缀，
   * 否则会拼出 {@code .../api/v1/api/v1/classrooms/.../submissions/file} → 404。
   * 其它组合（空 base + 带前缀 path、绝对 base + 裸 path）保持原样。
   */
  window.classroomUrl = function (base, path) {
    var b = String(base || '');
    var p = String(path || '');
    while (b.length > 1 && b.charAt(b.length - 1) === '/') b = b.slice(0, -1);
    if (/\/api\/v1$/.test(b) && p.indexOf('/api/v1') === 0) {
      p = p.slice('/api/v1'.length);
    }
    // 2026-11-16：base 为同源空串时（回环地址被归一化 / 未配置），
    // ClassroomAPI 内部传的是裸路径 /classrooms/...，而 dev 代理与 nginx 只按
    // /api/v1 前缀分流到 classroom-service；不补前缀会落到静态站 404。
    // 端点常量（apiPaths.js）自带 /api/v1，已带则不重复补。
    if (b === '' && p.charAt(0) === '/' && p.indexOf('/api/v1') !== 0) {
      p = '/api/v1' + p;
    }
    return b + p;
  };

  function _classroomUrl(apiBaseUrl, path) {
    return window.classroomUrl(apiBaseUrl, path);
  }

  const ClassroomAPI = {
    // ---- 课堂接入 ----
    enterClassroom: function (apiBaseUrl, scheduleId, displayName) {
      // 修复「参与者/视频 tile 显示 userId 而非真名」：进课堂时把展示名带给后端，
      // 后端 EnterClassroomReq.displayName 已有该字段，membership.display_name 不再被兜底成 userId。
      var body = {};
      if (displayName != null && displayName !== '') body.displayName = displayName;
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/enter'), method: 'post', data: body });
    },
    leaveClassroom: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/leave'), method: 'post' });
    },
    getClassroomStatus: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/status'), method: 'get' });
    },
    // 包3·P2：媒体进房配置（provider/topology/token/iceServers 由服务端派生，客户端不改写）
    getRtcConfig: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/rtc/config'), method: 'get' });
    },
    startClass: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/start'), method: 'post' });
    },
    endClass: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/end'), method: 'post' });
    },
    // 课堂状态切换（LIVE ⇄ PAUSED）：暂停期间师生均不可发布音视频/白板/聊天
    pauseClass: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/pause'), method: 'post' });
    },
    resumeClass: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/resume'), method: 'post' });
    },

    // ---- 成员管理 ----
    kickMember: function (apiBaseUrl, scheduleId, userId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/members/' + encodeURIComponent(userId) + '/kick'), method: 'post' });
    },
    // F1-06 同学名单：返回课堂全部成员，供参与者面板渲染（含未进课堂的成员）
    getMembers: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/members'), method: 'get' });
    },

    // ---- 签到/出勤 ----
    getAttendance: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/attendance'), method: 'get' });
    },
    manualAdjust: function (apiBaseUrl, scheduleId, userId, reason) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/attendance/manual-adjust'), method: 'post', data: { userId: userId, reason: reason } });
    },
    // F2-07 学生历史出勤：按当前登录用户跨课堂聚合（path 不带 /api/v1，由 normalizeUrl 补前缀）
    getMyAttendanceHistory: function (apiBaseUrl) {
      return request({ url: _classroomUrl(apiBaseUrl, '/attendance/history'), method: 'get' });
    },

    // ---- 讲稿 ----
    uploadMaterial: function (apiBaseUrl, scheduleId, formData) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/materials'), method: 'post', data: formData });
    },
    getMaterials: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/materials'), method: 'get' });
    },
    // 包3·P2：当前生效讲稿（含签名 URL 与当前页码），学生进房/刷新定位用
    getCurrentMaterial: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/materials/current'), method: 'get' });
    },
    turnPage: function (apiBaseUrl, scheduleId, materialId, page) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/materials/' + encodeURIComponent(materialId) + '/page'), method: 'put', data: { page: page } });
    },
    // 2026-11-17：删除资料（教师/管理员）+ 指定课堂内展示哪一份
    deleteMaterial: function (apiBaseUrl, scheduleId, materialId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/materials/' + encodeURIComponent(materialId)), method: 'delete' });
    },
    selectCurrentMaterial: function (apiBaseUrl, scheduleId, materialId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/materials/' + encodeURIComponent(materialId) + '/current'), method: 'put' });
    },

    // ---- 点名 ----
    initiateRollCall: function (apiBaseUrl, scheduleId, targetUserId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/rollcall'), method: 'post', data: { targetUserId: targetUserId } });
    },
    answerRollCall: function (apiBaseUrl, scheduleId, rollcallId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/rollcall/' + encodeURIComponent(rollcallId) + '/answer'), method: 'post' });
    },
    getRollCallList: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/rollcall'), method: 'get' });
    },

    // ---- 学生作品 ----
    submitWork: function (apiBaseUrl, scheduleId, data) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/submissions'), method: 'post', data: data });
    },
    getSubmissions: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/submissions'), method: 'get' });
    },
    reviewSubmission: function (apiBaseUrl, scheduleId, submissionId, comment, score) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/submissions/' + encodeURIComponent(submissionId) + '/review'), method: 'put', data: { comment: comment, score: score } });
    },

    // ---- 录制回放 ----
    getRecordings: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/recordings/' + encodeURIComponent(scheduleId)), method: 'get' });
    },
    getPlaybackUrl: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/recordings/' + encodeURIComponent(scheduleId) + '/playback'), method: 'get' });
    },
    // 包3·P2：开始/停止录制（教师）、查询录制状态
    startRecording: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/recording/start'), method: 'post' });
    },
    stopRecording: function (apiBaseUrl, scheduleId, recordingId, ossKey) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/recording/' + encodeURIComponent(recordingId) + '/stop'), method: 'post', data: { ossKey: ossKey } });
    },
    getRecordingState: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/classrooms/' + encodeURIComponent(scheduleId) + '/recording/state'), method: 'get' });
    },

    // ---- 运营后台 ----
    monitorClassrooms: function (apiBaseUrl, status) {
      return request({ url: _classroomUrl(apiBaseUrl, '/admin/classrooms/monitor'), method: 'get', data: { status: status } });
    },
    remoteEndClass: function (apiBaseUrl, scheduleId) {
      return request({ url: _classroomUrl(apiBaseUrl, '/admin/classrooms/' + encodeURIComponent(scheduleId) + '/end'), method: 'post' });
    }
  };

  window.ClassroomAPI = ClassroomAPI;