-- 工单月度汇总里已有数据的最新月份，用作“数据截至”的日期

SELECT TO_CHAR(MAX(order_month), 'YYYY-MM') AS latest_month
FROM mart.mv_service_monthly
