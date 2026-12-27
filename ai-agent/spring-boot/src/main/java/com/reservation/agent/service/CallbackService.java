package com.reservation.agent.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.crypto.WecomCryptoService;
import com.reservation.agent.queue.RedisQueueService;
import org.springframework.stereotype.Service;
import org.w3c.dom.Document;

import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilderFactory;
import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;

/** 企业微信回调：渠道解析 → 验签 → 解密 → 限频 → MsgId 幂等 → 入队，<5s 返回 success。 */
@Service
public class CallbackService {
    public static class CallbackHttpException extends RuntimeException {
        public final int status;
        public CallbackHttpException(int status, String message) {
            super(message);
            this.status = status;
        }
    }

    public static class ChannelConfig {
        public long tenantId;
        public String corpId;
        public String agentId;
        public String token;
        public String encodingAesKey;
        public String secret;
        public String channelType;
    }

    private final AgentProperties props;
    private final WecomCryptoService crypto;
    private final RedisQueueService queue;
    private final ObjectMapper mapper;

    public CallbackService(AgentProperties props, WecomCryptoService crypto,
                           RedisQueueService queue, ObjectMapper mapper) {
        this.props = props;
        this.crypto = crypto;
        this.queue = queue;
        this.mapper = mapper;
    }

    public ChannelConfig resolveChannel(String corpId, String agentId) {
        String cid = safe(corpId);
        String aid = safe(agentId);
        if (props.callbackChannels != null && !props.callbackChannels.trim().isEmpty()) {
            try {
                JsonNode root = mapper.readTree(props.callbackChannels);
                if (root != null && root.isObject()) {
                    var fields = root.fields();
                    while (fields.hasNext()) {
                        var entry = fields.next();
                        String[] parts = entry.getKey().split(":", 2);
                        String keyCorp = parts[0];
                        String keyAgent = parts.length > 1 ? parts[1] : "";
                        if (keyCorp.equals(cid) && (keyAgent.isEmpty() || keyAgent.equals(aid))) {
                            JsonNode cfg = entry.getValue();
                            ChannelConfig ch = new ChannelConfig();
                            ch.corpId = keyCorp;
                            ch.agentId = keyAgent;
                            ch.tenantId = cfg.path("tenant_id").asLong(props.defaultTenantId);
                            ch.token = cfg.path("token").asText("");
                            ch.encodingAesKey = cfg.path("encoding_aes_key").asText("");
                            ch.secret = cfg.path("secret").asText("");
                            ch.channelType = cfg.path("channel_type").asText("wecom_group");
                            return ch;
                        }
                    }
                }
            } catch (Exception e) {
                // CALLBACK_CHANNELS 非法时退回全局单应用配置
            }
        }
        if (!props.corpId.isEmpty() && !props.token.isEmpty() && !props.encodingAesKey.isEmpty()) {
            if (cid.isEmpty() || cid.equals(props.corpId)) {
                if (aid.isEmpty() || aid.equals(props.agentId)) {
                    ChannelConfig ch = new ChannelConfig();
                    ch.corpId = props.corpId;
                    ch.agentId = safe(props.agentId);
                    ch.tenantId = props.defaultTenantId;
                    ch.token = props.token;
                    ch.encodingAesKey = props.encodingAesKey;
                    ch.secret = safe(props.secret);
                    ch.channelType = "wecom_group";
                    return ch;
                }
            }
        }
        return null;
    }

    public String verifyEchostr(String corpId, String agentId, String msgSignature,
                                String timestamp, String nonce, String echostr) {
        ChannelConfig ch = resolveChannel(corpId, agentId);
        if (ch == null) throw new CallbackHttpException(403, "channel config missing");
        if (!crypto.verifySignature(ch.token, safe(timestamp), safe(nonce), safe(echostr),
                safe(msgSignature), props.callbackTimestampTtl)) {
            throw new CallbackHttpException(403, "signature invalid");
        }
        try {
            return crypto.decrypt(ch.encodingAesKey, safe(echostr), ch.corpId);
        } catch (Exception e) {
            throw new CallbackHttpException(403, "echostr decrypt failed");
        }
    }

    public String receive(byte[] body, String corpId, String agentId, String msgSignature,
                          String timestamp, String nonce) {
        if (body == null || body.length == 0) return "success";
        if (body.length > props.callbackBodyMaxBytes) {
            throw new CallbackHttpException(413, "callback body too large");
        }
        ChannelConfig ch = resolveChannel(corpId, agentId);
        if (ch == null) throw new CallbackHttpException(403, "channel config missing");
        String encryptMsg = extractEncrypt(body);
        if (!crypto.verifySignature(ch.token, safe(timestamp), safe(nonce), encryptMsg,
                safe(msgSignature), props.callbackTimestampTtl)) {
            throw new CallbackHttpException(403, "signature invalid");
        }
        String plainXml;
        try {
            plainXml = crypto.decrypt(ch.encodingAesKey, encryptMsg, ch.corpId);
        } catch (Exception e) {
            throw new CallbackHttpException(403, "decrypt failed");
        }
        Map<String, String> msg = parseInboundXml(plainXml, ch.tenantId, ch.channelType);
        if (!props.redisEnabled) {
            throw new CallbackHttpException(503, "Redis unavailable for idempotency");
        }
        if (!queue.checkRateLimit(ch.tenantId, msg.get("from_user"))) {
            return "success";
        }
        String key = queue.msgKey(msg.get("msg_id"), String.join("|",
                String.valueOf(ch.tenantId), safe(msg.get("from_user")), safe(msg.get("msg_type")),
                safe(msg.get("create_time")), safe(msg.get("text"))));
        try {
            if (!queue.acquireIdempotency(key)) return "success";
        } catch (Exception e) {
            throw new CallbackHttpException(503, "Redis unavailable for idempotency");
        }
        try {
            msg.put("corp_id", ch.corpId);
            msg.put("agent_id", ch.agentId);
            queue.enqueue(mapper.writeValueAsString(msg));
        } catch (Exception e) {
            try { queue.releaseIdempotency(key); } catch (Exception ignored) { }
            throw new CallbackHttpException(503, "Redis stream unavailable");
        }
        return "success";
    }

    private String extractEncrypt(byte[] body) {
        try {
            DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
            factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
            factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
            factory.setFeature("http://xml.org/sax/features/external-general-entities", false);
            factory.setFeature("http://xml.org/sax/features/external-parameter-entities", false);
            Document doc = factory.newDocumentBuilder().parse(new ByteArrayInputStream(body));
            doc.getDocumentElement().normalize();
            var nodes = doc.getElementsByTagName("Encrypt");
            return nodes.getLength() > 0 ? safe(nodes.item(0).getTextContent()) : "";
        } catch (Exception e) {
            throw new CallbackHttpException(400, "invalid xml");
        }
    }

    public Map<String, String> parseInboundXml(String plainXml, long tenantId, String channel) {
        try {
            DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
            factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
            factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
            Document doc = factory.newDocumentBuilder()
                    .parse(new ByteArrayInputStream(plainXml.getBytes(StandardCharsets.UTF_8)));
            doc.getDocumentElement().normalize();
            Map<String, String> msg = new LinkedHashMap<>();
            msg.put("tenant_id", String.valueOf(tenantId));
            msg.put("msg_id", text(doc, "MsgId"));
            msg.put("from_user", text(doc, "FromUserName"));
            msg.put("to_user", text(doc, "ToUserName"));
            msg.put("create_time", text(doc, "CreateTime"));
            msg.put("msg_type", text(doc, "MsgType").isEmpty() ? "text" : text(doc, "MsgType"));
            msg.put("agent_id", text(doc, "AgentID"));
            msg.put("text", text(doc, "Content"));
            msg.put("channel", channel == null || channel.isEmpty() ? "wecom_group" : channel);
            return msg;
        } catch (Exception e) {
            throw new CallbackHttpException(400, "invalid plain xml");
        }
    }

    private String text(Document doc, String tag) {
        var nodes = doc.getElementsByTagName(tag);
        return nodes.getLength() > 0 ? safe(nodes.item(0).getTextContent()).trim() : "";
    }

    private String safe(String s) {
        return s == null ? "" : s;
    }
}
