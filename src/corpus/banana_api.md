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
  "classes": { "0": "unripe", "1": "ripe", "2": "overripe", "3": "rotten" }
}
```

Java 返回自己的状态，外加 Python 后端在不在。这个探测结果缓存 3 秒——一开始每次都同步探一次，健康检查要等 300 多毫秒（实测首次 334ms），缓存之后回到毫秒级。

### `POST /predict`

`multipart/form-data`，字段名固定是 `file`，传 jpg 或 png。

```json
{
  "filename": "banana_01.jpg",
  "image_size": [1280, 960],
  "backend": "onnxruntime",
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
| `bbox_xyxy` | 原图坐标，不是 640×640 的输入坐标。letterbox 的缩放比和 padding 都还原回去了 |
| `inference_ms` | 端到端，含解码、预处理、推理、NMS |
| `detections` | 按置信度降序。没有目标时是空数组，`num_detections` 为 0 |

预处理用 letterbox（等比缩到 640、其余补边），同时把缩放比和偏移记下来，推理完再把框换算回原图。直接 resize 会改长宽比，框会跟着变形，这个坑我在标注工具里踩过一次，后来两边都统一成 letterbox。

## 错误码

| 码 | 什么情况 | 哪版会返回 |
|---|---|---|
| `400` | 图片解析不了（不是图片、文件损坏、格式不支持） | 两版 |
| `404` | 路径不存在 | Java |
| `405` | 方法不对，比如用 GET 请求 `/predict` | Java |
| `413` | 请求体超限 | Java |
| `500` | 内部异常（Python 侧推理报错） | 两版 |
| `502` | Java 转发失败 | Java |
| `503` | Python 后端连不上 | Java |
| `504` | Python 后端超时 | Java |

错误体统一是 `{"error": "<原因>"}`。

Java 侧把 502 / 503 / 504 分开，是因为这三种情况处理方式完全不同：502 是转发层自己的问题，503 是后端进程没了，504 是后端卡住了。合成一个 500 的话，排障就得翻日志，不能先看一眼状态码。

## ONNX 和 PyTorch 结果是否一致

`Train_Pipeline/` 导出了 ONNX，同时也留了 PyTorch 权重，可以拿来对齐：

1. 同一张图分别走 PyTorch 和 ONNX Runtime；
2. 比类别 id 和还原后的框坐标；
3. 类别相同、框的 IoU > 0.95 就算一致。

这一步不是验模型准不准，是验导出有没有坏。ONNX 转换时算子替换、输入尺寸写错、NMS 参数不一致，都会让结果悄悄偏一点，而文件本身不会报任何错。

## 已知的限制

- 测试集 4 张，mAP50 = 0.622、`rotten` 的 AP50 = 0 只能说明链路是通的，不能当效果结论；
- Java 版不持模型，Python 后端停了它就只剩 `/health` 能用，这是有意划的边界；
- `/predict` 一次只收一张图，没做 batch。
