-- 行级安全：<reader_role> 读 agent.v_customer_service 时，只能看到“当前用户”所属大区的行。
-- “当前用户”来自会话变量 app.user_id，由 MCP server 在每次查询前写入
-- （DataApi.read_only 的 session_vars 参数），模型接触不到。
--
-- 实测得到的行为：
--   - 会话变量没有设置时，current_setting('app.user_id', FALSE) 返回 NULL，查询结果为 0 行。
--   - 用户不在映射表里，结果为 0 行。
--   - WITH 里声明的列类型必须和视图里的列类型完全一致（含长度），否则 ATTACH 报错。
--   - 数据库超级用户不受策略约束。
--
-- 前提：能以 <reader_role> 身份执行 SQL 的只有 MCP server，而且它只提供固定工具。
-- 如果有人能用这个角色执行任意 SQL，他可以自己写入 app.user_id，这条策略就拦不住他。

CREATE RLS POLICY agent_scope_by_user
WITH (region VARCHAR(30))
USING (
    region IN (
        SELECT region
        FROM agent.user_scope
        WHERE user_id = current_setting('app.user_id', FALSE)
    )
);

-- 让策略本身可以读映射表（角色不需要、也不应该有这个权限）
GRANT SELECT ON agent.user_scope TO RLS POLICY agent_scope_by_user;

ATTACH RLS POLICY agent_scope_by_user ON agent.v_customer_service TO ROLE <reader_role>;

ALTER TABLE agent.v_customer_service ROW LEVEL SECURITY ON;
