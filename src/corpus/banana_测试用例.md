# 测试用例

针对两套服务：Python（`Serve_API/`，8000）与 Java（`Serve_API_Java/`，8081）。
执行方式：手工 + curl；执行日期 2026-12-06。

## 一、Java 服务（8081）

| 编号 | 用例 | 前置条件 | 步骤 | 预期 | 实测 |
|---|---|---|---|---|---|
| TC-01 | 健康检查-后端在线 | Python 服务已启动 | `GET /health` | 200，`python":"up"` | 通过 |
| TC-02 | 健康检查-后端离线 | 停掉 Python 服务 | `GET /health` | 200，`python":"down"` | 通过 |
| TC-03 | 健康检查-重复调用性能 | 同上 | 连续调用两次，记录耗时 | 第二次显著更快（缓存命中） | 通过（390ms → 2.9ms） |
| TC-04 | 正常推理 | 有可用后端 | `POST /predict`，body 为 4 字节 | 200，透传后端 JSON | 通过 |
| TC-05 | 空请求体 | 任意 | `POST /predict`，body 为空 | 400，`empty body` | 通过 |
| TC-06 | 请求体超限 | 任意 | `POST /predict`，body 11MB | 413，`body too large`，且不占满内存 | 通过（4.6ms 拒绝） |
| TC-07 | 方法不合法 | 任意 | `GET /predict` | 405，`use POST` | 通过 |
| TC-08 | 路径不存在 | 任意 | `GET /nope` | 404，JSON 错误体 | 通过 |
| TC-09 | 后端不可用降级 | 停掉后端 | `POST /predict`（小 body） | 503，`python backend not reachable` | 通过 |
| TC-10 | 统计正确性 | 已发若干请求 | `GET /stats` | total / errors 与实际请求数一致 | 通过 |
| TC-11 | 请求日志落盘 | 已发请求 | 查看 `logs/requests.csv` | 每条请求一行，含时间/方法/路径/状态/耗时 | 通过 |
| TC-12 | 并发 4 请求 | 服务已启动 | 并行发起 4 个 `GET /health` | 全部返回 200，无异常 | 通过 |

## 二、Python 服务（8000）

| 编号 | 用例 | 步骤 | 预期 |
|---|---|---|---|
| TC-13 | 健康检查 | `GET /health` | 200，返回 backend 类型、模型路径、类别表 |
| TC-14 | 正常图片推理 | `/docs` 上传香蕉图 | 200，`detections` 含 class_name 与 confidence |
| TC-15 | Swagger 可用 | 浏览器打开 `/docs` | 页面正常，可展开 `/predict` |
| TC-16 | 非图片文件 | 上传 txt 文件 | 4xx 或明确错误信息（见缺陷 D-004） |

## 三、质检脚本（`label_audit.py`）

| 编号 | 用例 | 步骤 | 预期 | 实测 |
|---|---|---|---|---|
| TC-17 | 默认阈值 | `python label_audit.py Banana_Ripeness/dataset` | 104 图、24 张命中超大框、通过率 76.9% | 通过 |
| TC-18 | 校准阈值 | 加 `--max-area 0.92` | 8 张命中、通过率 92.3% | 通过 |
| TC-19 | 报告生成 | 同上 | 生成 `质检报告_auto.md`，含面积分位与问题清单 | 通过 |
| TC-20 | 非法类别 id | 构造 `cls=9` 的标注 | 应报"类别越界" | **未通过**（见缺陷 D-003） |

## 覆盖说明

- 已覆盖：状态码（200/400/404/405/413/503）、降级、日志、统计、性能回归、阈值两档；
- 未覆盖：并发压力（>100）、超时（后端假死 10s）、跨域、鉴权——这四项当前实现本身不支持（见缺陷 D-005 与各自 README 的局限）。
