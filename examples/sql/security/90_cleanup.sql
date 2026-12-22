-- 删除 10 到 40 建的全部对象，顺序与创建相反。用管理员身份执行。

DETACH MASKING POLICY agent_mask_customer_name ON agent.v_customer_service(customer_name) FROM ROLE <reader_role>;

DROP MASKING POLICY agent_mask_customer_name;

ALTER TABLE agent.v_customer_service ROW LEVEL SECURITY OFF;

DETACH RLS POLICY agent_scope_by_user ON agent.v_customer_service FROM ROLE <reader_role>;

DROP RLS POLICY agent_scope_by_user;

DROP VIEW agent.v_customer_service;

DROP TABLE agent.user_scope;

REVOKE USAGE ON SCHEMA agent FROM ROLE <reader_role>;

DROP SCHEMA agent;
