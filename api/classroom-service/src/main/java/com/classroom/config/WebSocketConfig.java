package com.classroom.config;

import com.classroom.ws.ClassroomSignalHandler;
import com.classroom.ws.HeartbeatHandler;
import com.classroom.ws.WhiteboardHandler;
import com.classroom.ws.WsHandshakeAuthInterceptor;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.socket.config.annotation.EnableWebSocket;
import org.springframework.web.socket.config.annotation.WebSocketConfigurer;
import org.springframework.web.socket.config.annotation.WebSocketHandlerRegistry;
import org.springframework.web.socket.server.standard.ServletServerContainerFactoryBean;

/**
 * WebSocket 端点注册：
 * - /ws/classrooms/{scheduleId}/whiteboard  白板协作信令（F4-07~10）
 * - /ws/classrooms/{scheduleId}/heartbeat   心跳/在线状态（F3-02~04）
 * - /ws/classrooms/{scheduleId}/signal      课堂信令广播（F4-11~14, F3-05）
 *
 * <p>三条通道都必须挂 {@link WsHandshakeAuthInterceptor}：它校验 access_token、
 * 解析 scheduleId 写入 session 属性、并断言「这堂课归你」。
 * 没有它，三条通道对匿名用户完全敞开（修复前的状态）。
 */
@Configuration
@EnableWebSocket
public class WebSocketConfig implements WebSocketConfigurer {

    private final WhiteboardHandler whiteboardHandler;
    private final HeartbeatHandler heartbeatHandler;
    private final ClassroomSignalHandler signalHandler;
    private final WsHandshakeAuthInterceptor authInterceptor;

    public WebSocketConfig(WhiteboardHandler whiteboardHandler,
                           HeartbeatHandler heartbeatHandler,
                           ClassroomSignalHandler signalHandler,
                           WsHandshakeAuthInterceptor authInterceptor) {
        this.whiteboardHandler = whiteboardHandler;
        this.heartbeatHandler = heartbeatHandler;
        this.signalHandler = signalHandler;
        this.authInterceptor = authInterceptor;
    }

    /**
     * 放大 WebSocket 单帧缓冲到 64KB（2026-12-03）。
     *
     * <p>根因：Spring WebSocket 默认 text/binary buffer 各 8192 字节。屏幕共享用 dual 模式时
     * SDP 有 3 条 m-line（audio / camera / screen）+ trickle 之外的候选，单帧轻松超过 8KB。
     * 超限后容器直接抛 TextMessage 过大异常并关闭连接——实测表现是「教师端一发 rtc-offer，
     * signal 通道立刻断开、800ms 后重连」，对端永远收不到完整 SDP，PC 卡在 have-local-offer，
     * 学生端一条轨都收不到。摄像头单轨时 SDP 小、不会触发，所以只在开共享后出问题。</p>
     *
     * <p>不放大到无限：64KB 足够容纳双流 SDP，又不会给单条连接开无上限内存。
     * 这里必须返回 ServletServerContainerFactoryBean 而不是只在 handler 上调 buffer，
     * 否则默认容器仍按 8KB 拦截；nginx 侧的 proxy_read_timeout 已是 3600s，无需再动。</p>
     */
    @Bean
    public ServletServerContainerFactoryBean createWebSocketContainer() {
        ServletServerContainerFactoryBean container = new ServletServerContainerFactoryBean();
        container.setMaxTextMessageBufferSize(65536);
        container.setMaxBinaryMessageBufferSize(65536);
        return container;
    }

    @Override
    public void registerWebSocketHandlers(WebSocketHandlerRegistry registry) {
        // allowedOriginPatterns 保持 "*"：前端可能从任意域名/端口同源进来（云托管、IP 直连、本地 8080），
        // 真正的准入控制由握手拦截器的 JWT + 课堂归属校验负责，不依赖 Origin。
        registry.addHandler(whiteboardHandler, "/ws/classrooms/{scheduleId}/whiteboard")
                .addInterceptors(authInterceptor)
                .setAllowedOriginPatterns("*");
        registry.addHandler(heartbeatHandler, "/ws/classrooms/{scheduleId}/heartbeat")
                .addInterceptors(authInterceptor)
                .setAllowedOriginPatterns("*");
        registry.addHandler(signalHandler, "/ws/classrooms/{scheduleId}/signal")
                .addInterceptors(authInterceptor)
                .setAllowedOriginPatterns("*");
    }
}
