package com.reservation.config; 

import com.reservation.interceptor.TenantInterceptor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;
//MVC拦截器注册配置
@Configuration
public class WebMvcConfig implements WebMvcConfigurer {

    @Autowired
    private TenantInterceptor tenantInterceptor;

    /**
     * 排除路径：免登录入口的**第四处同步点**（另三处：SecurityConfig 的 permitAll、
     * JwtAuthenticationFilter.WHITELIST_PATHS、check-authz-declarative 的 PERMIT_ALL）。
     * 页面、登录、注册、公开接口、静态资源没有登录态，不应走租户校验；
     * 漏配的症状是请求穿过 Security 与 JwtFilter 后，被 TenantInterceptor
     * 以「无 Authorization 头」为由 401 —— 公开端点整体失效，且只在运行时才暴露
     * （2026-10-13 实测：wechat-register 与 promo 四个公开端点两次踩中，
     *  已由 check-authz-declarative 守卫新增「第四同步点」校验兜底）。
     */
    private static final String[] EXCLUDE_PATTERNS = {
            "/", "/index", "/index.html",
            "/admin.html", "/platform_admin.html", "/student.html", "/teacher.html",
            "/teacherInfo.html", "/teacherPublishedProfile.html",
            "/logBrowser.html", "/auditLog.html",
            "/booking", "/booking.html",
            "/api/v1/booking",
            "/teacher/published/latest-public",
            "/api/v1/teacher/published/latest-public",
            "/teacher/published/public-get",
            "/api/v1/teacher/published/public-get",
            "/teacher/published/public-list",
            "/api/v1/teacher/published/public-list",
            "/schedule/getAvailableSchedule",
            "/api/v1/schedule/getAvailableSchedule",
            "/login", "/auth/login", "/api/v1/auth/login", "/auth/refreshToken", "/api/v1/auth/refreshToken", "/auth/logout", "/api/v1/auth/logout",
            "/user/register", "/api/v1/user/register",
            "/user/account/exist", "/api/v1/user/account/exist",
            "/api/v1/auth/wechat-login", "/auth/wechat-login",
            // 微信直接注册（场景 C）：与 wechat-login 同为免登录入口，两种路径形态都要放
            "/api/v1/auth/wechat-register", "/auth/wechat-register",
            // 微信 PC 扫码登录/绑定（P2，免登录/无租户上下文）：qr 生成 state、
            // qr/status 轮询（state 即凭证）、pc-callback 微信回调。
            // 第四同步点：与 SecurityConfig/JwtFilter/PERMIT_ALL 同步，双路径形态。
            "/api/v1/auth/wechat/qr", "/auth/wechat/qr",
            "/api/v1/auth/wechat/qr/status", "/auth/wechat/qr/status",
            "/api/v1/auth/wechat/pc-callback", "/auth/wechat/pc-callback",
            // 推广公开端点（免登录，不带 token）：推广码校验/点击计数、两条注册路径、
            // 路径2 租户编码校验。防刷在 PromoService.checkRegisterAbuse 内，不依赖登录态。
            "/api/v1/promo/referral/validate", "/promo/referral/validate",
            "/api/v1/promo/register-tenant", "/promo/register-tenant",
            "/api/v1/promo/register-user", "/promo/register-user",
            "/api/v1/tenant/validate-code", "/tenant/validate-code",
            // 行业字典选项（推广落地页匿名读取，第四同步点：与 SecurityConfig/JwtFilter/PERMIT_ALL 同步）
            "/api/v1/industry/options", "/industry/options",
            "/term/map", "/api/v1/term/map",
            "/interfaces", "/api/v1/interfaces",
            "/tenant/name", "/api/v1/tenant/name",
            // 服务运行信息（无登录态/无租户上下文，须跳过租户校验）
            "/system/info", "/api/v1/system/info", "/apiInfo", "/api/v1/apiInfo",
            // 协议/隐私政策公开阅读端点（免登录/无租户上下文，第四同步点：与 SecurityConfig/JwtFilter/PERMIT_ALL 同步）
            "/api/v1/legal/doc", "/legal/doc",
            // 教师已上传图片公开伺服（免登录/无租户上下文，第四同步点：与 SecurityConfig/JwtFilter/PERMIT_ALL 同步，
            // 双路径形态；GET /api/v1/teacher/professional/file/** 与裸 /teacher/professional/file/**）
            "/api/v1/teacher/professional/file/**", "/teacher/professional/file/**",
            // classroom-service 回调端点（HMAC 签名鉴权，不走 JWT/无租户上下文）
            // 四处白名单同步：SecurityConfig / JwtFilter / WebMvcConfig / authz PERMIT_ALL
            // 双路径形态；前缀 classroom-callback 刻意避开前端课堂路由 /api/v1/classrooms/**
            "/api/v1/classroom-callback/attendance", "/classroom-callback/attendance",
            "/api/v1/classroom-callback/events", "/classroom-callback/events",
            "/api/v1/classroom-callback/alerts", "/classroom-callback/alerts",
            "/api/v1/classroom-callback/reconcile", "/classroom-callback/reconcile",
            // 智能客服 Agent 只读问答（HMAC 签名鉴权，无 JWT/无登录态租户上下文）
            // 四处白名单同步：SecurityConfig / JwtFilter / WebMvcConfig / authz PERMIT_ALL
            // 第四同步点按精确双路径形态核对，故 6 端点 × 两种形态逐一登记。
            "/api/v1/agent/query/teachers", "/agent/query/teachers",
            "/api/v1/agent/query/public-schedule", "/agent/query/public-schedule",
            "/api/v1/agent/query/student-schedule", "/agent/query/student-schedule",
            "/api/v1/agent/query/teacher-profile", "/agent/query/teacher-profile",
            "/api/v1/agent/query/retention-config", "/agent/query/retention-config",
            "/api/v1/agent/verify/guardian", "/agent/verify/guardian",
            "/api/v1/agent/dict", "/agent/dict",
            "/js/**", "/css/**", "/images/**", "/favicon.ico",
            "/error"
    };

    @Override
    public void addInterceptors(InterceptorRegistry registry) {
        // 说明：控制器实际映射在根路径下（/tenant、/monitor、/course 等），
        // 此前只注册 /api/** 会导致租户上下文与会话续期完全不生效，
        // 现改为全路径注册，仅放行无需登录的公开路径
        registry.addInterceptor(tenantInterceptor)
                .addPathPatterns("/**")
                .excludePathPatterns(EXCLUDE_PATTERNS);
    }
}