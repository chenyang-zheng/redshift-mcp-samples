-- 名称：客户服务画像
-- 说明：每家客户（医院）的累计工单量、P1 工单数、累计服务费用和最近一次工单日期，用于客户 360 与重点客户排名。
-- 粒度：customer_id
-- 上游：dwd.fact_service_order, dwd.dim_customer, dwd.dim_geo

CREATE MATERIALIZED VIEW mart.mv_customer_service
AUTO REFRESH NO
AS
SELECT c.customer_id,
       c.customer_name,
       c.hospital_level,
       g.province,
       g.region,
       COUNT(*)                                          AS order_cnt,
       SUM(CASE WHEN o.priority = 'P1' THEN 1 ELSE 0 END) AS p1_order_cnt,
       SUM(o.parts_cost + o.labor_cost)                  AS cost_sum,
       MAX(o.order_date)                                 AS last_order_date
FROM dwd.fact_service_order o
JOIN dwd.dim_customer c ON c.customer_id = o.customer_id
JOIN dwd.dim_geo g      ON g.province_id = c.province_id
GROUP BY c.customer_id,
         c.customer_name,
         c.hospital_level,
         g.province,
         g.region;
