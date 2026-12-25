"""Convert the published Greek OCR weights (safetensors) to the ONNX file Folio ships.

Source model: https://huggingface.co/fffoivos/greek-ocr (v0.11, width x2, Apache-2.0) - a line recogniser for
modern and polytonic Greek, also Latin and mixed lines, trained on real scans. Only its weights and character
table are used; the network below is a compact re-implementation of the published "compact" architecture.

Needs torch, onnx and safetensors, which the app itself does not. Use a separate environment:
    py -3.11 -m venv conv
    conv\\Scripts\\python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
    conv\\Scripts\\python -m pip install onnx onnxscript safetensors onnxruntime
    conv\\Scripts\\python packaging\\convert_greek_ocr.py <folder with model.safetensors + codec.json> <out.onnx>
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

import torch
import torch.nn as nn
import torch.nn.functional as F

SHA256 = "281cb274733da42c8964862118c4bd658e26b68f6e878f234fbb9c82fb0e8f8a"   # x2/model.safetensors, v0.11
WIDTH = 2


class ConvBNAct(nn.Module):
    def __init__(self, a: int, b: int, stride):
        super().__init__()
        self.conv = nn.Conv2d(a, b, 3, stride=stride, padding=1)
        self.bn = nn.BatchNorm2d(b)

    def forward(self, x):
        return F.gelu(self.bn(self.conv(x)))


class LocalBlock(nn.Module):
    def __init__(self, c: int):
        super().__init__()
        self.dwconv = nn.Conv2d(c, c, 7, padding=3, groups=c)
        self.norm = nn.LayerNorm(c)
        self.fc1 = nn.Linear(c, 4 * c)
        self.fc2 = nn.Linear(4 * c, c)

    def forward(self, x):
        y = self.dwconv(x).permute(0, 2, 3, 1)
        y = self.fc2(F.gelu(self.fc1(self.norm(y))))
        return x + y.permute(0, 3, 1, 2)


class Attention(nn.Module):
    """nn.MultiheadAttention's weights, written out so that ONNX Runtime can optimise it."""

    def __init__(self, c: int, heads: int = 8):
        super().__init__()
        self.h, self.d = heads, c // heads
        self.in_proj_weight = nn.Parameter(torch.empty(3 * c, c))
        self.in_proj_bias = nn.Parameter(torch.empty(3 * c))
        self.out_proj = nn.Linear(c, c)

    def forward(self, x, mask):
        b, n, c = x.shape
        q, k, v = F.linear(x, self.in_proj_weight, self.in_proj_bias).chunk(3, dim=-1)
        q = q.reshape(b, n, self.h, self.d).transpose(1, 2)
        k = k.reshape(b, n, self.h, self.d).permute(0, 2, 3, 1)
        v = v.reshape(b, n, self.h, self.d).transpose(1, 2)
        a = torch.softmax(torch.matmul(q, k) / math.sqrt(self.d) + mask, dim=-1)
        return self.out_proj(torch.matmul(a, v).transpose(1, 2).reshape(b, n, c))


class GlobalBlock(nn.Module):
    def __init__(self, c: int):
        super().__init__()
        self.norm1 = nn.LayerNorm(c)
        self.attn = Attention(c)
        self.norm2 = nn.LayerNorm(c)
        self.fc1 = nn.Linear(c, 4 * c)
        self.fc2 = nn.Linear(4 * c, c)

    def forward(self, x, mask):
        x = x + self.attn(self.norm1(x), mask)
        return x + self.fc2(F.gelu(self.fc1(self.norm2(x))))


class GreekOcr(nn.Module):
    def __init__(self, n_classes: int):
        super().__init__()
        c0, c1, c2, c3 = (c * WIDTH for c in (48, 64, 128, 256))
        self.c = c3
        self.stem = nn.Sequential(ConvBNAct(1, c0, 2), ConvBNAct(c0, c1, 2))
        self.stage1 = nn.Sequential(*[LocalBlock(c1) for _ in range(3)])
        self.down1 = ConvBNAct(c1, c2, (2, 1))
        self.stage2 = nn.Sequential(*[LocalBlock(c2) for _ in range(6)])
        self.down2 = ConvBNAct(c2, c3, (2, 1))
        self.stage3 = nn.ModuleList([GlobalBlock(c3) for _ in range(3)])
        self.norm = nn.LayerNorm(c3)
        self.head = nn.Linear(c3, n_classes)
        half = c3 // 4
        omega = torch.exp(-math.log(10000.0) * torch.arange(half, dtype=torch.float32) / half)
        y = torch.arange(3, dtype=torch.float32)[:, None] * omega[None]
        self.register_buffer("omega", omega, persistent=False)
        self.register_buffer("row", torch.cat([torch.sin(y), torch.cos(y)], 1), persistent=False)   # [3, c/2]

    def forward(self, x, frames):
        """x: [B, 1, 48, W] in -1..1; frames: [B] valid time steps (ceil(width / 4)) -> probabilities [B, T, C]."""
        x = self.down2(self.stage2(self.down1(self.stage1(self.stem(x)))))
        b, t = x.shape[0], x.shape[3]
        steps = torch.arange(t, device=x.device)
        ang = steps.to(torch.float32)[:, None] * self.omega[None]
        col = torch.cat([torch.sin(ang), torch.cos(ang)], 1)                                         # [T, c/2]
        pe = torch.cat([self.row[:, None].expand(3, t, self.c // 2), col[None].expand(3, t, self.c // 2)], 2)
        x = x.permute(0, 2, 3, 1) + pe[None]
        x = x.reshape(b, 3 * t, self.c)
        pad = (steps[None] >= frames[:, None]).to(torch.float32) * -1e9                             # [B, T]
        mask = pad[:, None].expand(b, 3, t).reshape(b, 1, 1, 3 * t)
        for blk in self.stage3:
            x = blk(x, mask)
        x = self.norm(x.reshape(b, 3, t, self.c).mean(1))
        return torch.softmax(self.head(x), dim=-1)


def main(src: str, out: str) -> None:
    import numpy as np
    import onnx
    import onnxruntime as ort
    from safetensors.torch import load_file
    weights = Path(src) / "model.safetensors"
    digest = hashlib.sha256(weights.read_bytes()).hexdigest()
    if digest != SHA256:
        raise SystemExit(f"unexpected weights: {digest}")
    codec = json.loads((Path(src) / "codec.json").read_text(encoding="utf-8"))
    chars = [""] * (len(codec["atoms"]) + 1)
    for a in codec["atoms"]:
        chars[a["id"]] = a.get("ch") or chr(int(a["cp"][2:], 16))
    model = GreekOcr(len(chars))
    model.load_state_dict(load_file(str(weights)), strict=True)
    model.eval()
    x, n = torch.randn(2, 1, 48, 640), torch.tensor([160, 90])
    torch.onnx.export(model, (x, n), out, input_names=["x", "frames"], output_names=["probs"], opset_version=17,
                      dynamic_axes={"x": {0: "b", 3: "w"}, "frames": {0: "b"}, "probs": {0: "b", 1: "t"}}, dynamo=False)
    m = onnx.load(out)
    for key, value in {"character": json.dumps(chars[1:], ensure_ascii=False), "normalize": "NFD",
                       "source": "https://huggingface.co/fffoivos/greek-ocr v0.11 x2", "license": "Apache-2.0"}.items():
        p = m.metadata_props.add()
        p.key, p.value = key, value
    onnx.checker.check_model(m)
    onnx.save(m, out)
    s = ort.InferenceSession(out, providers=["CPUExecutionProvider"])
    for b, w in ((1, 320), (3, 1284)):          # other shapes than the traced one
        x, n = torch.randn(b, 1, 48, w), torch.randint(20, w // 4, (b,))
        with torch.no_grad():
            want = model(x, n).numpy()
        got = s.run(None, {"x": x.numpy(), "frames": n.numpy()})[0]
        print(f"batch {b} width {w}: largest difference {np.abs(want - got).max():.2e}")
        assert np.abs(want - got).max() < 1e-3
    print(out, Path(out).stat().st_size // 1024, "KB", hashlib.sha256(Path(out).read_bytes()).hexdigest())


if __name__ == "__main__":
    main(*sys.argv[1:3])
