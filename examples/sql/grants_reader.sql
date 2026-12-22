-- 只读身份的授权示例。用管理员身份执行一次；尖括号里的内容换成你自己的名字。
--
--   <reader_role>   数据库角色，例如 mcp_reader
--   <mart_schema>   允许 MCP 读取的 schema（汇总层），例如 mart
--   <owner_user>    在该 schema 里建表/建视图的数据库用户
--   <db_user>       MCP server 登录后对应的数据库用户：
--                     - 用 IAM 角色经 Data API 登录时是 IAMR:<IAM 角色名>
--                     - 用 IAM 用户登录时是 IAM:<IAM 用户名>
--                     - 用 REDSHIFT_MCP_DB_USER 或密钥登录时就是那个数据库用户
--                   该用户首次登录后才会出现在库里，所以先让 MCP server 连一次再执行最后一句。

CREATE ROLE <reader_role>;

-- 只开放汇总层，不开放明细层
GRANT USAGE ON SCHEMA <mart_schema> TO ROLE <reader_role>;
GRANT SELECT ON ALL TABLES IN SCHEMA <mart_schema> TO ROLE <reader_role>;

-- 以后在该 schema 里新建的表和视图自动可读
ALTER DEFAULT PRIVILEGES FOR USER <owner_user> IN SCHEMA <mart_schema> GRANT SELECT ON TABLES TO ROLE <reader_role>;

-- 默认情况下任何用户都能在 public schema 里建表，收回它
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

GRANT ROLE <reader_role> TO "<db_user>";
