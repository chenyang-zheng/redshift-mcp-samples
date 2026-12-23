# 示例 SQL

一套医疗设备售后服务场景的示例，数据为合成数据。它演示两件事：汇总层怎么建，以及用户身份怎么从 MCP 服务传到数据库。

**行和列的控制由数据平台完成，不是 MCP 服务的职责。** `security/` 只是其中一种做法的示例，你的数据平台已有其他方案时，不需要照搬。

## 文件

| 文件 | 内容 | 验证状态 |
|---|---|---|
| `grants_reader.sql` | 只读数据库角色的授权，带占位符 | 由实测过的版本改写成占位符 |
| `marts/10_mv_service_monthly.sql` | 工单月度汇总，增量刷新的物化视图 | 同上 |
| `marts/20_mv_region_yearly.sql` | 大区年度汇总，建在月度汇总之上的嵌套物化视图 | 同上 |
| `marts/30_mv_customer_service.sql` | 客户服务画像 | 同上 |
| `marts/40_mv_install_base.sql` | 装机保有量 | 同上 |
| `queries/*.sql` | 2 条可直接交给 `query` 工具执行的取数 SQL | 冒烟测试覆盖 |
| `security/10_schema_and_scope.sql` | 给 Agent 读的专用 schema，数据范围映射表和 3 个示例用户 | 文件本身在 Redshift Serverless 上执行过 |
| `security/20_product_view.sql` | 数据产品视图 | 同上 |
| `security/30_row_level_security.sql` | 行级安全策略，按会话变量 `app.user_id` 过滤 | 同上 |
| `security/40_masking.sql` | 动态脱敏策略，客户名只留前两个字 | 同上 |
| `security/90_cleanup.sql` | 删除 `security/` 建的全部对象 | 同上 |

- `security/` 下的文件里，`<reader_role>` 要换成你的只读数据库角色名。
- 要跑 `examples` 工具集和 `scripts/smoke_test.py --examples`，需要先建好 `marts/` 的物化视图和 `security/10` 到 `40` 的对象。

汇总层的设计要点：指标只存可累加的 SUM 和 COUNT，比率在查询时用 `SUM(分子) / SUM(分母)` 计算。这样物化视图可以增量刷新，上卷结果也不会算错。

## 用户身份怎么传到数据库

工具 `top_customers_by_cost` 取数时传入 `session_vars`（会话变量）。服务把一次调用拼成一个批量请求，在同一个事务里先写变量再查询：

```sql
BEGIN READ ONLY;
SELECT set_config('app.user_id', :session_var_0, TRUE);   -- 值是绑定参数，TRUE 表示只在本事务内有效
SELECT ... FROM agent.v_customer_service ...;              -- 数据库的行级安全策略按 app.user_id 过滤
ROLLBACK;
```

每个批量请求是一个独立的数据库会话，所以变量不会留到下一次调用，不同用户之间不会串。数据库侧的建法见 `security/`。

以下行为在 Redshift Serverless 上实测过：

| 情况 | 结果 |
|---|---|
| 用户在映射表里有 1 个大区 | 只返回该大区的行 |
| 用户在映射表里有 2 个大区 | 返回这 2 个大区的行 |
| 用户不在映射表里 | 0 行 |
| 没有写会话变量 | 0 行 |
| 只读角色直接读映射表 | `permission denied` |
| 挂了脱敏策略的列 | 只读角色读到的是脱敏后的值，管理员读到原值 |
| 策略里声明的列类型与视图的列类型长度不同 | 挂策略时报错，必须完全一致 |
| 只读角色对底层汇总表也有 SELECT 权限 | 直接读底层表不受视图上的策略约束 |

最后一行意味着：要让按用户过滤真正生效，只读角色应当只被授予放数据产品视图的那个 schema。
