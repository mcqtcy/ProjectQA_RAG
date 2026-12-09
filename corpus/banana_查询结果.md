# SQL 查询结果

数据源：`Banana_Ripeness/dataset`（train/valid/test），库文件 `分析/banana.db`

## 每类框数与占比

| cls | name | n | pct |
|---|---|---|---|
| 0 | unripe | 26 | 25.0 |
| 1 | ripe | 26 | 25.0 |
| 2 | overripe | 26 | 25.0 |
| 3 | rotten | 26 | 25.0 |

## 各子集图片数与框数

| split | images | boxes | boxes_per_image |
|---|---|---|---|
| test | 4 | 4 | 1.0 |
| train | 96 | 96 | 1.0 |
| valid | 4 | 4 | 1.0 |

## 框面积分布（分位）

| p0 | p50 | p90 | p95 | p100 |
|---|---|---|---|---|
| 0.506 | 0.727 | 0.847 | 0.983 | 0.993 |

## 不同阈值下的“超大框”命中数（阈值敏感度）

| thr | hits | pct |
|---|---|---|
| 0.8 | 24 | 23.1 |
| 0.85 | 10 | 9.6 |
| 0.9 | 8 | 7.7 |
| 0.92 | 8 | 7.7 |

## 各类框面积均值（判断类别是否混进异常框）

| name | n | avg_area | min_area | max_area |
|---|---|---|---|---|
| unripe | 26 | 0.772 | 0.673 | 0.971 |
| ripe | 26 | 0.767 | 0.631 | 0.993 |
| overripe | 26 | 0.736 | 0.623 | 0.837 |
| rotten | 26 | 0.671 | 0.506 | 0.806 |

## 框中心点是否偏向画面某一区域

| avg_cx | avg_cy | center_x | center_y | total |
|---|---|---|---|---|
| 0.504 | 0.502 | 101 | 95 | 104 |

## 面积超过 0.92 的图片清单（质检问题图）

| split | name | cls | name_cn | area |
|---|---|---|---|---|
| train | train_034_o | 1 | ripe | 0.993 |
| train | train_035_f | 1 | ripe | 0.993 |
| train | train_036_b | 1 | ripe | 0.993 |
| train | train_040_o | 1 | ripe | 0.983 |
| train | train_041_f | 1 | ripe | 0.983 |
| train | train_042_b | 1 | ripe | 0.983 |
| train | train_005_f | 0 | unripe | 0.971 |
| train | train_006_b | 0 | unripe | 0.971 |
