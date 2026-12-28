package com.reservation.agent.config;

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;

/**
 * 管理端运营 API 的主库私有连接池（lesson_appointment）。
 *
 * <p>沿用现网 WP3 范式：<b>不注册第二个 DataSource Bean</b>，仅暴露命名为
 * {@code agentMainJdbcTemplate} 的 JdbcTemplate，避免 Spring Boot 的依赖注入歧义；
 * 连接池延迟初始化（{@code initializationFailTimeout=-1}），仅当
 * {@code AGENT_MAIN_DB_ENABLED=true} 且实际访问主库时才建立连接，
 * 不影响 Agent 回调与 Worker 的正常启动。
 *
 * <p>主库仅访问 {@code sys_tenant_agent_config}、{@code audit_log}，以及只读
 * {@code user}（缺省坐席名单 = 本租户全部管理员）；租户/绑定/工单/消息留痕仍全部落在独立的 {@code agent_center}。
 */
@Configuration
public class AgentAdminDbConfig {

    @Bean(name = "agentMainJdbcTemplate")
    public JdbcTemplate agentMainJdbcTemplate(AgentProperties props) {
        // characterEncoding 是 Java 字符集名（UTF-8），不是 MySQL 字符集名（utf8mb4）；
        // mysql-connector-j 9.x 传 utf8mb4 会抛 UnsupportedEncodingException。
        String javaCharset = "utf8mb4".equalsIgnoreCase(props.mainDbCharset)
                || "utf8".equalsIgnoreCase(props.mainDbCharset) ? "UTF-8" : props.mainDbCharset;
        HikariConfig cfg = new HikariConfig();
        cfg.setJdbcUrl("jdbc:mysql://" + props.mainDbHost + ":" + props.mainDbPort + "/" + props.mainDbName
                + "?useUnicode=true&characterEncoding=" + javaCharset
                + "&useSSL=false&allowPublicKeyRetrieval=true");
        cfg.setUsername(props.mainDbUser);
        cfg.setPassword(props.mainDbPassword);
        cfg.setDriverClassName("com.mysql.cj.jdbc.Driver");
        cfg.setPoolName("agent-main-pool");
        cfg.setMaximumPoolSize(4);
        cfg.setMinimumIdle(0);
        cfg.setConnectionTimeout(3000);
        cfg.setInitializationFailTimeout(-1);
        return new JdbcTemplate(new HikariDataSource(cfg));
    }
}
