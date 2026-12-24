Rules of the data (example - replace with the rules of your own data):
- Read the pre-aggregated views in schema `mart`. Detail tables are not exposed.
- Measures are additive sums and counts. Compute ratios as SUM(numerator) / SUM(denominator)
  (e.g. SLA rate = SUM(sla_met_cnt) / SUM(order_cnt)); never average a ratio.
- Dimension values are Chinese (e.g. region '华东', modality 'CT', order_type '故障维修').
