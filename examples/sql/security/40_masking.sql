-- 动态脱敏：<reader_role> 读到的客户名只保留前两个字，其余用 *** 代替。
-- 数据本身不变；有更高权限的角色仍然读到完整值。
-- 和行级安全一样，WITH 里的列类型必须和视图里的列类型完全一致。

CREATE MASKING POLICY agent_mask_customer_name
WITH (customer_name VARCHAR(120))
USING (CAST(LEFT(customer_name, 2) || '***' AS VARCHAR(120)));

ATTACH MASKING POLICY agent_mask_customer_name
ON agent.v_customer_service(customer_name)
TO ROLE <reader_role>;
