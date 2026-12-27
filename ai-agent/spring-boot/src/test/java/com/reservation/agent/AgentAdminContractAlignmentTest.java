package com.reservation.agent;

import org.junit.jupiter.api.Test;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashSet;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import static org.junit.jupiter.api.Assertions.*;

/** 跨工程契约断言：Spring Boot 管理端运营 API 与现网 api WP3 端点/DTO/权限规则逐项对齐。 */
class AgentAdminContractAlignmentTest {

    private static final Path ROOT = repoRoot();

    private static Path repoRoot() {
        Path p = Path.of("").toAbsolutePath().normalize();
        for (int i = 0; i < 8 && p != null; i++) {
            if (Files.exists(p.resolve("ai-agent/src/app/config.py"))) return p;
            p = p.getParent();
        }
        throw new IllegalStateException("cannot locate repository root");
    }

    private static final Path LEGACY_CONSOLE = ROOT.resolve("api/src/main/java/com/reservation/controller/AgentConsoleController.java");
    private static final Path LEGACY_CONFIG = ROOT.resolve("api/src/main/java/com/reservation/controller/AgentConfigController.java");
    private static final Path LEGACY_AUTHZ = ROOT.resolve("api/src/main/java/com/reservation/config/AuthzRules.java");
    private static final Path LEGACY_DTO = ROOT.resolve("api/src/main/java/com/reservation/agent/AgentAdminDTO.java");
    private static final Path JAVA_CONSOLE = ROOT.resolve("ai-agent/spring-boot/src/main/java/com/reservation/agent/controller/AgentAdminConsoleController.java");
    private static final Path JAVA_CONFIG = ROOT.resolve("ai-agent/spring-boot/src/main/java/com/reservation/agent/controller/AgentAdminConfigController.java");
    private static final Path JAVA_DTO = ROOT.resolve("ai-agent/spring-boot/src/main/java/com/reservation/agent/dto/AgentAdminDTO.java");

    private static final Pattern CLASS_MAPPING = Pattern.compile("@RequestMapping\\(\"([^\"]+)\"\\)");
    private static final Pattern MAPPING = Pattern.compile("@(Get|Post)Mapping\\(\"([^\"]+)\"\\)");

    private String read(Path p) throws Exception {
        assertTrue(Files.exists(p), "缺少契约参照文件: " + p);
        return Files.readString(p);
    }

    private Set<String> endpoints(String source, String defaultPrefix) {
        Matcher cm = CLASS_MAPPING.matcher(source);
        String prefix = cm.find() ? cm.group(1) : defaultPrefix;
        Set<String> out = new LinkedHashSet<>();
        Matcher m = MAPPING.matcher(source);
        while (m.find()) {
            out.add(m.group(1).toUpperCase() + " " + prefix + m.group(2));
        }
        return out;
    }

    @Test
    void allElevenAdminEndpointsMatchLegacyPathsWithAgentPrefix() throws Exception {
        Set<String> legacy = endpoints(read(LEGACY_CONSOLE), "");
        legacy.addAll(endpoints(read(LEGACY_CONFIG), ""));
        assertEquals(11, legacy.size(), "现网管理端运营端点应恰为 11 个");

        Set<String> java = endpoints(read(JAVA_CONSOLE), "");
        java.addAll(endpoints(read(JAVA_CONFIG), ""));
        assertEquals(11, java.size(), "Java 版管理端运营端点应恰为 11 个");

        for (String item : legacy) {
            String[] parts = item.split(" ", 2);
            assertTrue(java.contains(parts[0] + " /agent" + parts[1]),
                    "缺少对齐端点：" + parts[0] + " /agent" + parts[1]);
        }
    }

    @Test
    void authzRulesCoverSameElevenPaths() throws Exception {
        String authz = read(LEGACY_AUTHZ);
        Matcher m = Pattern.compile("new Rule\\(HttpMethod\\.(GET|POST), \"(/api/v1/agent/[^\"]+)\"").matcher(authz);
        Set<String> rules = new LinkedHashSet<>();
        while (m.find()) rules.add(m.group(1) + " " + m.group(2));
        assertEquals(11, rules.size());
        assertTrue(rules.contains("GET /api/v1/agent/config"));
        assertTrue(rules.contains("POST /api/v1/agent/bindings/audit"));
    }

    @Test
    void adminDtoRecordComponentsMatchLegacy() throws Exception {
        Pattern record = Pattern.compile("public record (\\w+)\\(([^)]*)\\)");
        java.util.Map<String, String> legacy = new java.util.LinkedHashMap<>();
        Matcher m = record.matcher(read(LEGACY_DTO));
        while (m.find()) legacy.put(m.group(1), normalizeComponents(m.group(2)));
        java.util.Map<String, String> java = new java.util.LinkedHashMap<>();
        m = record.matcher(read(JAVA_DTO));
        while (m.find()) java.put(m.group(1), normalizeComponents(m.group(2)));
        for (var entry : legacy.entrySet()) {
            assertEquals(entry.getValue(), java.get(entry.getKey()),
                    "DTO 字段白名单不一致：" + entry.getKey());
        }
    }

    private static String normalizeComponents(String raw) {
        StringBuilder sb = new StringBuilder();
        for (String part : raw.split(",")) {
            String[] tokens = part.trim().split("\\s+");
            if (tokens.length >= 2) sb.append(tokens[0]).append(' ').append(tokens[1]).append(';');
        }
        return sb.toString();
    }
}
