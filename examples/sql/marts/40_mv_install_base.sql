-- 名称：装机保有量
-- 说明：在装设备台数与目录价合计，按 大区/省份/医院等级/设备类别/档次/状态/装机年份 预聚合，用于装机结构与渗透分析。
-- 粒度：region × province × hospital_level × modality × tier × status × install_year
-- 上游：dwd.fact_install_base, dwd.dim_customer, dwd.dim_geo, dwd.dim_product

CREATE MATERIALIZED VIEW mart.mv_install_base
AUTO REFRESH NO
AS
SELECT g.region,
       g.province,
       c.hospital_level,
       p.modality,
       p.tier,
       a.status,
       CAST(EXTRACT(year FROM a.install_date) AS INTEGER) AS install_year,
       COUNT(*)                                           AS asset_cnt,
       SUM(p.list_price)                                  AS list_price_sum
FROM dwd.fact_install_base a
JOIN dwd.dim_customer c ON c.customer_id = a.customer_id
JOIN dwd.dim_geo g      ON g.province_id = c.province_id
JOIN dwd.dim_product p  ON p.product_id = a.product_id
GROUP BY g.region,
         g.province,
         c.hospital_level,
         p.modality,
         p.tier,
         a.status,
         CAST(EXTRACT(year FROM a.install_date) AS INTEGER);
