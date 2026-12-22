-- 名称：大区年度汇总（嵌套物化视图）
-- 说明：在月度 Cube 之上再上卷到 大区/设备类别/年，演示物化视图叠物化视图的层级上卷。刷新顺序必须在 mv_service_monthly 之后。
-- 粒度：region × modality × order_year
-- 上游：mart.mv_service_monthly

CREATE MATERIALIZED VIEW mart.mv_region_yearly
AUTO REFRESH NO
AS
SELECT region,
       modality,
       CAST(EXTRACT(year FROM order_month) AS INTEGER) AS order_year,
       SUM(order_cnt)                                  AS order_cnt,
       SUM(resolution_hours_sum)                       AS resolution_hours_sum,
       SUM(parts_cost_sum + labor_cost_sum)            AS cost_sum,
       SUM(sla_met_cnt)                                AS sla_met_cnt
FROM mart.mv_service_monthly
GROUP BY region,
         modality,
         CAST(EXTRACT(year FROM order_month) AS INTEGER);
