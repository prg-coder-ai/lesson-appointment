package com.reservation.agent;

import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.util.AgentCredentialCrypto;
import org.junit.jupiter.api.Test;

import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.util.Base64;

import static org.junit.jupiter.api.Assertions.*;

/** 凭据 AES-GCM 与现网 CryptoUtil.encrypt 格式兼容，且密钥缺失时 fail-closed。 */
class AgentCredentialCryptoTest {

    private static final String KEY_B64 = Base64.getEncoder().encodeToString(
            "0123456789abcdef0123456789abcdef".getBytes(StandardCharsets.UTF_8));

    private AgentCredentialCrypto crypto(String key) {
        AgentProperties props = new AgentProperties();
        props.agentContentEncryptKey = key;
        return new AgentCredentialCrypto(props);
    }

    @Test
    void roundTripAndMatchesLegacyFormat() throws Exception {
        AgentCredentialCrypto crypto = crypto(KEY_B64);
        String cipher = crypto.encrypt("my-wecom-token-43chars");
        assertNotEquals("my-wecom-token-43chars", cipher);
        assertEquals("my-wecom-token-43chars", crypto.decrypt(cipher));

        // 现网 CryptoUtil.encrypt 格式：Base64(12字节IV || 密文 || 16字节Tag)
        byte[] combined = Base64.getDecoder().decode(cipher);
        assertTrue(combined.length > 12 + 16);
        byte[] iv = new byte[12];
        byte[] body = new byte[combined.length - 12];
        System.arraycopy(combined, 0, iv, 0, 12);
        System.arraycopy(combined, 12, body, 0, body.length);
        Cipher legacy = Cipher.getInstance("AES/GCM/NoPadding");
        legacy.init(Cipher.DECRYPT_MODE,
                new SecretKeySpec(Base64.getDecoder().decode(KEY_B64), "AES"),
                new GCMParameterSpec(128, iv));
        assertEquals("my-wecom-token-43chars", new String(legacy.doFinal(body), StandardCharsets.UTF_8));
        assertNotEquals(cipher, crypto.encrypt("my-wecom-token-43chars")); // 随机 IV
    }

    @Test
    void failsClosedWhenKeyMissing() {
        assertThrows(IllegalStateException.class, () -> crypto("").encrypt("secret"));
        assertThrows(IllegalStateException.class, () -> crypto("not-base64!!!").encrypt("secret"));
    }

    @Test
    void extractsPhoneHmacIndex() {
        String hmac = "a".repeat(64);
        assertEquals(hmac, AgentCredentialCrypto.extractIndex(hmac + ":base64cipher"));
        assertNull(AgentCredentialCrypto.extractIndex("13800138000"));
        assertNull(AgentCredentialCrypto.extractIndex(null));
    }
}
