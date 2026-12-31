package com.reservation.agent;

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;

import javax.sql.DataSource;

/**
 * Agent 自有库（agent_center）独立 JDBC 出口（WP3）。
 *
 * <p><b>为什么不注册第二个 {@link DataSource} Bean</b>：Spring Boot 的
 * {@code DataSourceAutoConfiguration} 与 MyBatis-Plus 自动装配依赖容器里唯一的
 * 主数据源（lesson_appointment）。若再注册一个 DataSource Bean，会触发
 * {@code @ConditionalOnMissingBean(DataSource.class)} 失效或注入歧义，波及全站。
 * 因此这里把私有 Hikari 池封装在独立 {@link JdbcTemplate} 内，不暴露为 DataSource Bean。
 *
 * <p><b>只读/隔离口径</b>：agent_center 表自带 tenant_id 列，不复用主数据源的
 * {@code MybatisPlusInterceptor}（避免 TenantLineInnerInterceptor 与显式租户条件叠加/拼错），
 * 业务层 {@link AgentConsoleService} 所有 SQL 一律参数化绑定并显式按 tenant_id 过滤。
 * 数据库账号 {@code agent_app} 仅授 agent_center.* 的 DML，无 DDL、无业务库权限。
 */
@Configuration
public class AgentDataSourceConfig {

    @Bean(name = "agentJdbcTemplate")
    public JdbcTemplate agentJdbcTemplate(
            @Value("${spring.datasource.agent.url:}") String url,
            @Value("${spring.datasource.agent.username:}") String username,
            @Value("${spring.datasource.agent.password:}") String password,
            @Value("${spring.datasource.agent.driver-class-name:com.mysql.cj.jdbc.Driver}") String driverClass) {
        HikariConfig cfg = new HikariConfig();
        cfg.setJdbcUrl(url);
        cfg.setUsername(username);
        cfg.setPassword(password == null ? "" : password);
        cfg.setDriverClassName(driverClass);
        cfg.setMaximumPoolSize(4);
        cfg.setMinimumIdle(1);
        cfg.setConnectionTimeout(3000);
        cfg.setPoolName("agent-center-pool");
        return new JdbcTemplate(new HikariDataSource(cfg));
    }
}
