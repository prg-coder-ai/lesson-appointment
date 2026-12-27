package com.reservation.agent;

import com.reservation.agent.crypto.WecomCryptoService;
import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.util.Base64;

import static org.junit.jupiter.api.Assertions.*;

class WecomCryptoServiceTest {
    private final WecomCryptoService crypto = new WecomCryptoService();
    private static final String AES_KEY;
    static {
        byte[] raw = new byte[32];
        for (int i = 0; i < 32; i++) raw[i] = (byte) ('A' + i);
        AES_KEY = Base64.getEncoder().encodeToString(raw).replaceAll("=+$", "");
    }

    @Test
    void signatureVerifyAndTtl() {
        String ts = String.valueOf(System.currentTimeMillis() / 1000L);
        String enc = "ENCRYPTED_PAYLOAD";
        String sig = crypto.makeSignature("TOKEN", ts, "NONCE", enc);
        assertTrue(crypto.verifySignature("TOKEN", ts, "NONCE", enc, sig, 300));
        assertFalse(crypto.verifySignature("WRONG", ts, "NONCE", enc, sig, 300));
        assertFalse(crypto.verifySignature("TOKEN", "1000000000", "NONCE", enc, sig, 300));
        assertFalse(crypto.verifySignature("TOKEN", "not-a-number", "NONCE", enc, sig, 300));
    }

    @Test
    void encryptDecryptRoundTripWithPkcs7() {
        String xml = "<xml><MsgId>1234567890</MsgId><FromUserName>wm_abc</FromUserName>"
                + "<Content>张老师下周的课表</Content><AgentID>1000002</AgentID></xml>";
        String enc = crypto.encrypt(AES_KEY, xml, "wwtestcorp");
        assertEquals(xml, crypto.decrypt(AES_KEY, enc, "wwtestcorp"));
        assertThrows(IllegalArgumentException.class, () -> crypto.decrypt(AES_KEY, enc, "othercorp"));
        assertThrows(IllegalArgumentException.class, () -> crypto.decrypt("badkey", enc, "wwtestcorp"));
    }
}
