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
        return db.listActiveChildren(tenantId, externalUserid);
    }
}
