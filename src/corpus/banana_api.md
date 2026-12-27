# 推理接口：Python 与 Java 两版

同一个项目里放了两份推理服务，接口约定一样，代码各写各的：

| | `Serve_API/` | `Serve_API_Java/` |
|---|---|---|
| 语言 | Python 3 | Java 21（`com.sun.net.httpserver`） |
| 端口 | 8000 | 8081 |
| 推理 | 加载 `model.onnx`，ONNX Runtime 跑 | 不加载模型，转发给 Python 那边 |
| 依赖 | FastAPI、uvicorn、onnxruntime、pillow、numpy | 无第三方依赖 |
| 额外的东西 | 带一个中文试用页 `/` | 请求日志写 CSV、按状态码计数、后端存活探测缓存 3 秒 |

写两份不是为了显得技术栈多。原因是课程设计要求服务端要能独立跑，而我手上只有 Python 的训练和导出流程，就先用 FastAPI 把接口跑通；后来想知道同一份接口换 Java 实现，处理错误和耗时的思路会差在哪，于是又写了一遍。两版可以只跑一个，也可以一起跑。

## 接口

### `GET /health`

Python 返回模型信息：

```json
{
  "status": "ok",
  "backend": "onnxruntime",
  "model": "model.onnx",
  "model_version": "716ba4dd2655",
  "input_size": 416,
  "model_size_bytes": 12143749,
  "classes": { "0": "unripe", "1": "ripe", "2": "overripe", "3": "rotten" }
}
```

Java 返回自己的状态，外加 Python 后端在不在。这个探测结果缓存 3 秒——一开始每次都同步探一次，健康检查要等 300 多毫秒（实测首次 334ms），缓存之后回到毫秒级。

### `GET /model/version` 与 `GET /model.onnx`

- `/model/version` 返回 `model_version`（sha256 前 12 位）、完整 `sha256`、`input_size`、`size_bytes`、`backend`；小程序/客户端可用它判断本地模型缓存是否过期。
- `/model.onnx` 返回 ONNX 文件（当前版本 `716ba4dd2655`，输入 `[1,3,416,416]`，输出 `[1,8,3549]`，约 12.65 MB），响应头带 `ETag`、`X-Model-Version` 与 `Cache-Control: no-cache`。

### `POST /predict`

`multipart/form-data`，字段名固定是 `file`，传 jpg 或 png。

```json
{
  "filename": "banana_01.jpg",
  "image_size": [1280, 960],
  "backend": "onnxruntime",
  "model_version": "716ba4dd2655",
  "num_detections": 1,
  "detections": [
    {
      "class_id": 1,
      "class_name": "ripe",
      "confidence": 0.9412,
      "bbox_xyxy": [312.5, 208.0, 901.3, 780.6]
    }
  ],
  "inference_ms": 46.8
}
```

几个字段容易看错：

| 字段 | 说明 |
|---|---|
| `bbox_xyxy` | 原图坐标，不是 416×416 的输入坐标。letterbox 的缩放比和 padding 都还原回去了 |
| `inference_ms` | 端到端，含解码、预处理、推理、NMS |
| `model_version` | 本次推理所用模型的版本号（sha256 前 12 位），与 `/health`、`/model/version` 一致 |
| `detections` | 按置信度降序。没有目标时是空数组，`num_detections` 为 0 |

预处理用 letterbox（等比缩到 416、其余补边），同时记录缩放比与偏移，推理后把框换算回原图。直接 resize 会改变长宽比并使框变形；标注工具曾出现框偏移，两端现已统一为 letterbox。

## 错误码

| 码 | 什么情况 | 哪版会返回 |
|---|---|---|
| `400` | 图片解析不了（空文件、不是图片、格式损坏） | 两版 |
| `404` | 路径不存在 | 两版 |
| `405` | 方法不对，比如用 GET 请求 `/predict` | 两版 |
| `413` | 请求体超过 10MB 上限 | 仅 Java（Python 侧不设请求体上限，靠部署层限制） |
| `415` | Content-Type 既不是 `image/*` 也不是 `application/octet-stream` | 两版 |
| `422` | 缺 `file` 字段或表单校验失败 | 仅 Python（FastAPI 自动校验） |
| `500` | 内部异常（Python 侧推理报错） | 两版 |
| `502` | Java 转发失败 | Java |
| `503` | Python 后端连不上 | Java |
| `504` | Python 后端超时 | Java |

错误体有两种形状：

- Java 的全部错误、以及 Python 的 `400 / 415 / 500`，统一是 `{"error": "<原因>"}`；
- Python 的 `404 / 405 / 422` 由 FastAPI 默认处理，返回 `{"detail": ...}`：405 带 `Allow: POST` 响应头，422 的 `detail` 是校验错误数组（缺字段时 `loc` 为 `["body", "file"]`、`type` 为 `missing`）。

Java 侧把 502 / 503 / 504 分开，是因为这三种情况处理方式完全不同：502 是转发层自己的问题，503 是后端进程没了，504 是后端卡住了。合成一个 500 的话，排障就得翻日志，不能先看一眼状态码。

## ONNX 和 PyTorch 结果是否一致

`Train_Pipeline/` 导出了 ONNX，同时也留了 PyTorch 权重，可以拿来对齐：

1. 同一张图分别走 PyTorch 和 ONNX Runtime；
2. 比类别 id 和还原后的框坐标；
3. 类别相同、框的 IoU > 0.95 就算一致。

这一步不是验模型准不准，是验导出有没有坏。ONNX 转换时算子替换、输入尺寸写错、NMS 参数不一致，都会让结果悄悄偏一点，而文件本身不会报任何错。

## 已知的限制

- 新测试集 93 张（其中 rotten 只有 3 张），水平镜像跨 split 修复并重训后新模型 mAP50 = 0.9298、mAP50-95 = 0.8176、Precision = 0.9154、Recall = 0.9245；rotten 的 AP50 = 1.0000、AP50-95 = 0.7495，仅作小样本参考，不能当稳定能力；
- Java 版不持模型，Python 后端停了它就只剩 `/health` 能用，这是有意划的边界；
- `/predict` 一次只收一张图，没做 batch。
