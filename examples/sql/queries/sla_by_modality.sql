-- 某一年各设备类别的工单量、平均修复时长与 SLA 达成率（全国）

SELECT modality,
       SUM(order_cnt)                                                        AS order_cnt,
       ROUND(SUM(resolution_hours_sum) / NULLIF(SUM(order_cnt), 0), 2)       AS avg_resolution_hours,
       ROUND(100.0 * SUM(sla_met_cnt) / NULLIF(SUM(order_cnt), 0), 2)        AS sla_rate_pct,
       SUM(cost_sum)                                                         AS cost_sum
FROM mart.mv_region_yearly
WHERE order_year = CAST('2026' AS INTEGER)
GROUP BY modality
ORDER BY order_cnt DESC
