-- 名称：服务工单月度 Cube
-- 说明：工单量、修复时长、备件与人工费用、SLA 达成数的月度预聚合。比率类指标请用 SUM(分子)/SUM(分母) 在查询时计算。
-- 粒度：region × province × modality × order_type × priority × order_month
-- 上游：dwd.fact_service_order, dwd.dim_customer, dwd.dim_geo, dwd.dim_product

CREATE MATERIALIZED VIEW mart.mv_service_monthly
SORTKEY (order_month)
AUTO REFRESH NO
AS
SELECT g.region,
       g.province,
       p.modality,
       o.order_type,
       o.priority,
       CAST(DATE_TRUNC('month', o.order_date) AS DATE)  AS order_month,
       COUNT(*)                                         AS order_cnt,
       SUM(o.resolution_hours)                          AS resolution_hours_sum,
       SUM(o.parts_cost)                                AS parts_cost_sum,
       SUM(o.labor_cost)                                AS labor_cost_sum,
       SUM(CASE WHEN o.sla_met THEN 1 ELSE 0 END)       AS sla_met_cnt
FROM dwd.fact_service_order o
JOIN dwd.dim_customer c ON c.customer_id = o.customer_id
JOIN dwd.dim_geo g      ON g.province_id = c.province_id
JOIN dwd.dim_product p  ON p.product_id = o.product_id
GROUP BY g.region,
         g.province,
         p.modality,
         o.order_type,
         o.priority,
         CAST(DATE_TRUNC('month', o.order_date) AS DATE);
