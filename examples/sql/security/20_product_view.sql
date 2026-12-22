-- “数据产品视图”：建在汇总层之上，只暴露 Agent 需要的列。
-- 行级安全和脱敏都挂在这个视图上，底下的汇总层保持不变。
--
-- 注意：如果 <reader_role> 对底层的 mart.mv_customer_service 也有 SELECT 权限，
-- 它直接读底层对象时不受这里的策略约束。要让“按用户过滤”真正生效，
-- 该角色应当只被授予 agent 这个 schema。

CREATE VIEW agent.v_customer_service AS
SELECT customer_id,
       customer_name,
       hospital_level,
       province,
       region,
       order_cnt,
       p1_order_cnt,
       cost_sum,
       last_order_date
FROM mart.mv_customer_service;

GRANT SELECT ON agent.v_customer_service TO ROLE <reader_role>;
