-- 某大区按月的工单量、服务费用与 SLA 达成率趋势
-- 参数：:region 大区；:start_date、:end_date 起止月份的第一天（YYYY-MM-01）

SELECT TO_CHAR(order_month, 'YYYY-MM')                                       AS month,
       SUM(order_cnt)                                                        AS order_cnt,
       SUM(parts_cost_sum + labor_cost_sum)                                  AS cost_sum,
       ROUND(100.0 * SUM(sla_met_cnt) / NULLIF(SUM(order_cnt), 0), 2)        AS sla_rate_pct
FROM mart.mv_service_monthly
WHERE region = :region
  AND order_month BETWEEN CAST(:start_date AS DATE) AND CAST(:end_date AS DATE)
GROUP BY order_month
ORDER BY order_month
