-- 某省在用设备的装机结构：按设备类别和档次的台数与目录价合计

SELECT modality,
       tier,
       SUM(asset_cnt)      AS asset_cnt,
       SUM(list_price_sum) AS list_price_sum
FROM mart.mv_install_base
WHERE province = '广东'
  AND status = '在用'
GROUP BY modality, tier
ORDER BY asset_cnt DESC
