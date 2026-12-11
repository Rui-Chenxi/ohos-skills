# 模型文件

ONNX 模型体积较大（4.7 MB + 87 KB），不随仓库分发。使用前按下表放进本目录。

| 文件 | 用途 | 大小 | 来源 |
|---|---|---|---|
| `espcn-x2.onnx` | ESPCN 2x 快速管线 | 87 KB | [futre/Real-ESRGAN-ncnn-vulkan](https://github.com/nihui/realesrgan-ncnn-vulkan) 同源 ESPCN，或 PyTorch `torchvision` ESPCN 导出 |
| `realesr-general-x4v3.onnx` | Real-ESRGAN 4x 高质量管线 | 4.7 MB | [xinntao/Real-ESRGAN releases](https://github.com/xinntao/Real-ESRGAN/releases) 的 `realesr-general-x4v3.pth`，用 `torch.onnx.export` 转 ONNX |

## 转换要点

**ESPCN**：输入 `[1,1,H,W]`（Y 通道）、输出 `[1,1,2H,2W]`，动态 H/W。

**Real-ESRGAN general-x4v3**：输入 `[1,3,H,W]`、输出 `[1,3,4H,4W]`，opset ≥ 11，动态轴。

```python
import torch
from rrdbnet_arch import RRDBNet   # Real-ESRGAN 官方仓库

net = RRDBNet(num_in_ch=3, num_out_ch=3, num_feat=64,
              num_block=23, num_grow_ch=32, scale=4)
net.load_state_dict(torch.load("realesr-general-x4v3.pth")["params"], strict=True)
net.eval()

torch.onnx.export(
    net,
    torch.randn(1, 3, 64, 64),
    "realesr-general-x4v3.onnx",
    input_names=["input"], output_names=["output"],
    dynamic_axes={"input": {2: "h", 3: "w"}, "output": {2: "h4", 3: "w4"}},
    opset_version=11,
)
```

## 运行时依赖

推理走 `@ohos-ports/onnxruntime-node`（鸿蒙 aarch64 移植版）。首次使用在 skill 目录下装：

```bash
npm i @ohos-ports/onnxruntime-node
```

`node_modules` 已被 `.gitignore` 排除，不要提交。
