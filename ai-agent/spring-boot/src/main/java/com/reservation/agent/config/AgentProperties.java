package com.reservation.agent.config;

import org.springframework.boot.context.properties.ConfigurationProperties;

/** 与 ai-agent/src/.env.example 对齐的全部运行期配置项；真实凭据一律外部注入。 */
@ConfigurationProperties(prefix = "agent")
public class AgentProperties {
    public String corpId = "";
    public String agentId = "";
    public String secret = "";
    public String token = "";
    public String encodingAesKey = "";
    public String callbackChannels = "";
    public String appHost = "0.0.0.0";
    public int appPort = 8093;
    public boolean redisEnabled = true;

    public String agentApiHmacKey = "";
    public String javaApiBaseUrl = "http://127.0.0.1:8081";
    public String javaApiKeyId = "agent-core";
    public double javaApiTimeout = 5.0;
    public long defaultTenantId = 0;
    public String timeZone = "Asia/Shanghai";
    public int dictCacheTtl = 300;
    public int clarifyLimit = 2;

    public long callbackBodyMaxBytes = 1048576L;
    public int callbackTimestampTtl = 300;
    public long callbackIdempotencyTtl = 86400L;
    public int callbackRateLimitPerMinute = 60;

    /** stream（默认，与 Python 版 Stream 契约一致）/ list（Redis 3.0 兼容回退）。 */
    public String queueMode = "stream";
    public String streamKey = "agent:inbox";
    public String streamGroup = "agent-workers";
    public String retryStreamKey = "agent:retry";
    public String deadLetterStreamKey = "agent:dead_letter";

    public String inboxListKey = "agent:inbox:list";
    public String processingListKey = "agent:inbox:processing";
    public String retryListKey = "agent:retry:list";
    public String deadLetterListKey = "agent:dead_letter:list";
    public int workerConsumers = 2;
    public int workerBlockSeconds = 2;
    public int workerMaxRetries = 3;
    public double workerRetryBaseSeconds = 5.0;
    public long workerCleanupIntervalSeconds = 3600L;

    public String wecomApiBaseUrl = "https://qyapi.weixin.qq.com";
    public String wecomSendMode = "app";
    public int wecomTokenCacheTtl = 7000;
    public String wecomAgentUserids = "";
    public String wecomAgentUseridsByTenant = "";
    public String messageCenterBaseUrl = "http://127.0.0.1:8090";
    public String messageCenterJwtSecret = "";
    public int messageCenterJwtTtl = 3600;
    public String messageCenterInboxUserids = "";

    public String agentContentEncryptKey = "";
    public int retentionFallbackDays = 90;

    /** 3B 渠道配置缓存：管理端 /channels/save 后主动失效，TTL 兜底。 */
    public int channelCacheTtl = 300;

    /** 大模型（OpenAI 兼容协议）；三项均非空才启用，否则仅规则引擎。 */
    public String llmBaseUrl = "";
    public String llmApiKey = "";
    public String llmModel = "";
    public double llmTimeout = 8.0;
    public double llmConfidenceThreshold = 0.6;

    public boolean agentDbEnabled = false;
    public String agentDbType = "mysql";
    public String agentDbHost = "127.0.0.1";
    public int agentDbPort = 3306;
    public String agentDbName = "agent_center";
    public String agentDbUser = "";
    public String agentDbPassword = "";
    public String agentDbCharset = "utf8mb4";

    /** 管理端运营 API：与现网 JWT 同密钥（仅环境变量注入），主库只读配置表连接。 */
    public String adminJwtSecret = "";
    public boolean mainDbEnabled = false;
    public String mainDbHost = "127.0.0.1";
    public int mainDbPort = 3306;
    public String mainDbName = "lesson_appointment";
    public String mainDbUser = "";
    public String mainDbPassword = "";
    public String mainDbCharset = "utf8mb4";

    public String getCorpId() { return corpId; }
    public void setCorpId(String corpId) { this.corpId = corpId; }
    public String getAgentId() { return agentId; }
    public void setAgentId(String agentId) { this.agentId = agentId; }
    public String getSecret() { return secret; }
    public void setSecret(String secret) { this.secret = secret; }
    public String getToken() { return token; }
    public void setToken(String token) { this.token = token; }
    public String getEncodingAesKey() { return encodingAesKey; }
    public void setEncodingAesKey(String encodingAesKey) { this.encodingAesKey = encodingAesKey; }
    public String getCallbackChannels() { return callbackChannels; }
    public void setCallbackChannels(String callbackChannels) { this.callbackChannels = callbackChannels; }
    public String getAppHost() { return appHost; }
    public void setAppHost(String appHost) { this.appHost = appHost; }
    public int getAppPort() { return appPort; }
    public void setAppPort(int appPort) { this.appPort = appPort; }
    public boolean isRedisEnabled() { return redisEnabled; }
    public void setRedisEnabled(boolean redisEnabled) { this.redisEnabled = redisEnabled; }
    public String getAgentApiHmacKey() { return agentApiHmacKey; }
    public void setAgentApiHmacKey(String agentApiHmacKey) { this.agentApiHmacKey = agentApiHmacKey; }
    public String getJavaApiBaseUrl() { return javaApiBaseUrl; }
    public void setJavaApiBaseUrl(String javaApiBaseUrl) { this.javaApiBaseUrl = javaApiBaseUrl; }
    public String getJavaApiKeyId() { return javaApiKeyId; }
    public void setJavaApiKeyId(String javaApiKeyId) { this.javaApiKeyId = javaApiKeyId; }
    public double getJavaApiTimeout() { return javaApiTimeout; }
    public void setJavaApiTimeout(double javaApiTimeout) { this.javaApiTimeout = javaApiTimeout; }
    public long getDefaultTenantId() { return defaultTenantId; }
    public void setDefaultTenantId(long defaultTenantId) { this.defaultTenantId = defaultTenantId; }
    public String getTimeZone() { return timeZone; }
    public void setTimeZone(String timeZone) { this.timeZone = timeZone; }
    public int getDictCacheTtl() { return dictCacheTtl; }
    public void setDictCacheTtl(int dictCacheTtl) { this.dictCacheTtl = dictCacheTtl; }
    public int getClarifyLimit() { return clarifyLimit; }
    public void setClarifyLimit(int clarifyLimit) { this.clarifyLimit = clarifyLimit; }
    public long getCallbackBodyMaxBytes() { return callbackBodyMaxBytes; }
    public void setCallbackBodyMaxBytes(long callbackBodyMaxBytes) { this.callbackBodyMaxBytes = callbackBodyMaxBytes; }
    public int getCallbackTimestampTtl() { return callbackTimestampTtl; }
    public void setCallbackTimestampTtl(int callbackTimestampTtl) { this.callbackTimestampTtl = callbackTimestampTtl; }
    public long getCallbackIdempotencyTtl() { return callbackIdempotencyTtl; }
    public void setCallbackIdempotencyTtl(long callbackIdempotencyTtl) { this.callbackIdempotencyTtl = callbackIdempotencyTtl; }
    public int getCallbackRateLimitPerMinute() { return callbackRateLimitPerMinute; }
    public void setCallbackRateLimitPerMinute(int callbackRateLimitPerMinute) { this.callbackRateLimitPerMinute = callbackRateLimitPerMinute; }
    public String getQueueMode() { return queueMode; }
    public void setQueueMode(String queueMode) { this.queueMode = queueMode; }
    public String getStreamKey() { return streamKey; }
    public void setStreamKey(String streamKey) { this.streamKey = streamKey; }
    public String getStreamGroup() { return streamGroup; }
    public void setStreamGroup(String streamGroup) { this.streamGroup = streamGroup; }
    public String getRetryStreamKey() { return retryStreamKey; }
    public void setRetryStreamKey(String retryStreamKey) { this.retryStreamKey = retryStreamKey; }
    public String getDeadLetterStreamKey() { return deadLetterStreamKey; }
    public void setDeadLetterStreamKey(String deadLetterStreamKey) { this.deadLetterStreamKey = deadLetterStreamKey; }
    public String getInboxListKey() { return inboxListKey; }
    public void setInboxListKey(String inboxListKey) { this.inboxListKey = inboxListKey; }
    public String getProcessingListKey() { return processingListKey; }
    public void setProcessingListKey(String processingListKey) { this.processingListKey = processingListKey; }
    public String getRetryListKey() { return retryListKey; }
    public void setRetryListKey(String retryListKey) { this.retryListKey = retryListKey; }
    public String getDeadLetterListKey() { return deadLetterListKey; }
    public void setDeadLetterListKey(String deadLetterListKey) { this.deadLetterListKey = deadLetterListKey; }
    public int getWorkerConsumers() { return workerConsumers; }
    public void setWorkerConsumers(int workerConsumers) { this.workerConsumers = workerConsumers; }
    public int getWorkerBlockSeconds() { return workerBlockSeconds; }
    public void setWorkerBlockSeconds(int workerBlockSeconds) { this.workerBlockSeconds = workerBlockSeconds; }
    public int getWorkerMaxRetries() { return workerMaxRetries; }
    public void setWorkerMaxRetries(int workerMaxRetries) { this.workerMaxRetries = workerMaxRetries; }
    public double getWorkerRetryBaseSeconds() { return workerRetryBaseSeconds; }
    public void setWorkerRetryBaseSeconds(double workerRetryBaseSeconds) { this.workerRetryBaseSeconds = workerRetryBaseSeconds; }
    public long getWorkerCleanupIntervalSeconds() { return workerCleanupIntervalSeconds; }
    public void setWorkerCleanupIntervalSeconds(long workerCleanupIntervalSeconds) { this.workerCleanupIntervalSeconds = workerCleanupIntervalSeconds; }
    public String getWecomApiBaseUrl() { return wecomApiBaseUrl; }
    public void setWecomApiBaseUrl(String wecomApiBaseUrl) { this.wecomApiBaseUrl = wecomApiBaseUrl; }
    public String getWecomSendMode() { return wecomSendMode; }
    public void setWecomSendMode(String wecomSendMode) { this.wecomSendMode = wecomSendMode; }
    public int getWecomTokenCacheTtl() { return wecomTokenCacheTtl; }
    public void setWecomTokenCacheTtl(int wecomTokenCacheTtl) { this.wecomTokenCacheTtl = wecomTokenCacheTtl; }
    public String getWecomAgentUserids() { return wecomAgentUserids; }
    public void setWecomAgentUserids(String wecomAgentUserids) { this.wecomAgentUserids = wecomAgentUserids; }
    public String getWecomAgentUseridsByTenant() { return wecomAgentUseridsByTenant; }
    public void setWecomAgentUseridsByTenant(String wecomAgentUseridsByTenant) { this.wecomAgentUseridsByTenant = wecomAgentUseridsByTenant; }
    public String getMessageCenterBaseUrl() { return messageCenterBaseUrl; }
    public void setMessageCenterBaseUrl(String messageCenterBaseUrl) { this.messageCenterBaseUrl = messageCenterBaseUrl; }
    public String getMessageCenterJwtSecret() { return messageCenterJwtSecret; }
    public void setMessageCenterJwtSecret(String messageCenterJwtSecret) { this.messageCenterJwtSecret = messageCenterJwtSecret; }
    public int getMessageCenterJwtTtl() { return messageCenterJwtTtl; }
    public void setMessageCenterJwtTtl(int messageCenterJwtTtl) { this.messageCenterJwtTtl = messageCenterJwtTtl; }
    public String getMessageCenterInboxUserids() { return messageCenterInboxUserids; }
    public void setMessageCenterInboxUserids(String messageCenterInboxUserids) { this.messageCenterInboxUserids = messageCenterInboxUserids; }
    public String getAgentContentEncryptKey() { return agentContentEncryptKey; }
    public void setAgentContentEncryptKey(String agentContentEncryptKey) { this.agentContentEncryptKey = agentContentEncryptKey; }
    public int getRetentionFallbackDays() { return retentionFallbackDays; }
    public void setRetentionFallbackDays(int retentionFallbackDays) { this.retentionFallbackDays = retentionFallbackDays; }
    public int getChannelCacheTtl() { return channelCacheTtl; }
    public void setChannelCacheTtl(int channelCacheTtl) { this.channelCacheTtl = channelCacheTtl; }
    public String getLlmBaseUrl() { return llmBaseUrl; }
    public void setLlmBaseUrl(String llmBaseUrl) { this.llmBaseUrl = llmBaseUrl; }
    public String getLlmApiKey() { return llmApiKey; }
    public void setLlmApiKey(String llmApiKey) { this.llmApiKey = llmApiKey; }
    public String getLlmModel() { return llmModel; }
    public void setLlmModel(String llmModel) { this.llmModel = llmModel; }
    public double getLlmTimeout() { return llmTimeout; }
    public void setLlmTimeout(double llmTimeout) { this.llmTimeout = llmTimeout; }
    public double getLlmConfidenceThreshold() { return llmConfidenceThreshold; }
    public void setLlmConfidenceThreshold(double llmConfidenceThreshold) { this.llmConfidenceThreshold = llmConfidenceThreshold; }
    public boolean isAgentDbEnabled() { return agentDbEnabled; }
    public void setAgentDbEnabled(boolean agentDbEnabled) { this.agentDbEnabled = agentDbEnabled; }
    public String getAgentDbType() { return agentDbType; }
    public void setAgentDbType(String agentDbType) { this.agentDbType = agentDbType; }
    public String getAgentDbHost() { return agentDbHost; }
    public void setAgentDbHost(String agentDbHost) { this.agentDbHost = agentDbHost; }
    public int getAgentDbPort() { return agentDbPort; }
    public void setAgentDbPort(int agentDbPort) { this.agentDbPort = agentDbPort; }
    public String getAgentDbName() { return agentDbName; }
    public void setAgentDbName(String agentDbName) { this.agentDbName = agentDbName; }
    public String getAgentDbUser() { return agentDbUser; }
    public void setAgentDbUser(String agentDbUser) { this.agentDbUser = agentDbUser; }
    public String getAgentDbPassword() { return agentDbPassword; }
    public void setAgentDbPassword(String agentDbPassword) { this.agentDbPassword = agentDbPassword; }
    public String getAgentDbCharset() { return agentDbCharset; }
    public void setAgentDbCharset(String agentDbCharset) { this.agentDbCharset = agentDbCharset; }
    public String getAdminJwtSecret() { return adminJwtSecret; }
    public void setAdminJwtSecret(String adminJwtSecret) { this.adminJwtSecret = adminJwtSecret; }
    public boolean isMainDbEnabled() { return mainDbEnabled; }
    public void setMainDbEnabled(boolean mainDbEnabled) { this.mainDbEnabled = mainDbEnabled; }
    public String getMainDbHost() { return mainDbHost; }
    public void setMainDbHost(String mainDbHost) { this.mainDbHost = mainDbHost; }
    public int getMainDbPort() { return mainDbPort; }
    public void setMainDbPort(int mainDbPort) { this.mainDbPort = mainDbPort; }
    public String getMainDbName() { return mainDbName; }
    public void setMainDbName(String mainDbName) { this.mainDbName = mainDbName; }
    public String getMainDbUser() { return mainDbUser; }
    public void setMainDbUser(String mainDbUser) { this.mainDbUser = mainDbUser; }
    public String getMainDbPassword() { return mainDbPassword; }
    public void setMainDbPassword(String mainDbPassword) { this.mainDbPassword = mainDbPassword; }
    public String getMainDbCharset() { return mainDbCharset; }
    public void setMainDbCharset(String mainDbCharset) { this.mainDbCharset = mainDbCharset; }
}
