-- 给 Agent 读的专用 schema，以及“数据范围映射表”：哪个用户能看哪些大区。
-- 用管理员身份执行。尖括号里的内容换成你自己的名字。
--
--   <reader_role>   MCP server 登录后所属的数据库角色，例如 mcp_reader（见 ../grants_reader.sql）
--
-- 映射表不授权给 <reader_role>：模型即使能写 SQL 也读不到它，只有行级安全策略能读（见 30）。
-- 示例里的三个用户只是演示数据；实际的映射表由你的权限系统同步进来。

CREATE SCHEMA agent;

CREATE TABLE agent.user_scope (
    user_id VARCHAR(64) NOT NULL,
    region  VARCHAR(30) NOT NULL
);

INSERT INTO agent.user_scope VALUES
    ('u_east',  '华东'),
    ('u_south', '华南'),
    ('u_multi', '华东'),
    ('u_multi', '华北');

GRANT USAGE ON SCHEMA agent TO ROLE <reader_role>;
