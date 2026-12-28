package com.reservation.agent.service;

import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Map;

/** 2C 身份解析：仅返回已审核（verified=1、status=active）的子女列表。 */
@Service
public class IdentityService {
    private final AgentDbService db;

    public IdentityService(AgentDbService db) {
        this.db = db;
    }

    public List<Map<String, String>> resolveChildren(long tenantId, String externalUserid) {
        return resolveChildren(tenantId, externalUserid, null, null);
    }

    /** 与 Python identity.resolve_children 对齐：支持三字段身份 OR 匹配。 */
    public List<Map<String, String>> resolveChildren(long tenantId, String externalUserid,
                                                     String unionid, String openid) {
        return db.listActiveChildren(tenantId, externalUserid, unionid, openid);
    }
}
