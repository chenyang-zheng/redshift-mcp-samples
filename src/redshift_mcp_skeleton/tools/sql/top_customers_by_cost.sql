-- 累计服务费用最高的前 N 家客户
-- 参数：:top_n 返回的家数
-- 读的是带行级安全的视图 agent.v_customer_service：能看到哪些行由数据库按会话变量 app.user_id 决定，
-- 这里不写任何按用户过滤的条件。

SELECT rnk, customer_name, hospital_level, province, region, order_cnt, p1_order_cnt, cost_sum, last_order_date
FROM (
    SELECT customer_name, hospital_level, province, region, order_cnt, p1_order_cnt, cost_sum, last_order_date,
           ROW_NUMBER() OVER (ORDER BY cost_sum DESC, customer_id) AS rnk
    FROM agent.v_customer_service
) ranked
WHERE rnk <= CAST(:top_n AS INTEGER)
ORDER BY rnk
