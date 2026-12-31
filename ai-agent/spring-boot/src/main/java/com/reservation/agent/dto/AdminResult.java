package com.reservation.agent.dto;

import java.util.Set;

/**
 * 管理端统一响应，与现网 {@code com.reservation.common.Result} 契约一致：
 * primitive int code + message + data，失败码限定白名单。
 */
public record AdminResult<T>(int code, String message, T data) {

    private static final Set<Integer> ALLOWED_CODES = Set.of(200, 400, 401, 403, 404, 409, 500, 503);

    public static <T> AdminResult<T> success(T data, String message) {
        return new AdminResult<>(200, message, data);
    }

    public static <T> AdminResult<T> fail(int code, String message) {
        if (!ALLOWED_CODES.contains(code) || code == 200) {
            throw new IllegalArgumentException("非法失败码：" + code);
        }
        return new AdminResult<>(code, message, null);
    }
}
