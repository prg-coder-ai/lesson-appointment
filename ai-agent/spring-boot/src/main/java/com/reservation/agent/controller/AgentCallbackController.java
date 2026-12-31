package com.reservation.agent.controller;

import com.reservation.agent.service.CallbackService;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/** 回调走独立 /agent/ 前缀，保留 /callback 兼容别名（不进 /api/v1 白名单）。 */
@RestController
public class AgentCallbackController {
    private final CallbackService callback;

    public AgentCallbackController(CallbackService callback) {
        this.callback = callback;
    }

    @GetMapping(value = {"/agent/wecom/callback", "/callback"}, produces = MediaType.TEXT_PLAIN_VALUE)
    public ResponseEntity<String> verify(
            @RequestParam(value = "msg_signature", required = false) String msgSignature,
            @RequestParam(value = "timestamp", required = false) String timestamp,
            @RequestParam(value = "nonce", required = false) String nonce,
            @RequestParam(value = "echostr", required = false) String echostr,
            @RequestParam(value = "corp_id", required = false) String corpId,
            @RequestParam(value = "agent_id", required = false) String agentId) {
        try {
            return ResponseEntity.ok(callback.verifyEchostr(corpId, agentId, msgSignature, timestamp, nonce, echostr));
        } catch (CallbackService.CallbackHttpException e) {
            return ResponseEntity.status(e.status).body(e.getMessage());
        }
    }

    @PostMapping(value = {"/agent/wecom/callback", "/callback"}, produces = MediaType.TEXT_PLAIN_VALUE)
    public ResponseEntity<String> receive(
            @RequestBody(required = false) byte[] body,
            @RequestParam(value = "msg_signature", required = false) String msgSignature,
            @RequestParam(value = "timestamp", required = false) String timestamp,
            @RequestParam(value = "nonce", required = false) String nonce,
            @RequestParam(value = "corp_id", required = false) String corpId,
            @RequestParam(value = "agent_id", required = false) String agentId) {
        try {
            return ResponseEntity.ok(callback.receive(body, corpId, agentId, msgSignature, timestamp, nonce));
        } catch (CallbackService.CallbackHttpException e) {
            return ResponseEntity.status(e.status).body(e.getMessage());
        }
    }

    @GetMapping("/health")
    public Map<String, String> health() {
        return Map.of("status", "ok");
    }
}
