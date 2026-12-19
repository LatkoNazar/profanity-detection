import hashlib

import numpy as np
import soundfile as sf
import torch
from torch import nn


def read_clip(path, expected):
    pcm, rate = sf.read(path, dtype="int16")
    if rate != 16000 or pcm.ndim != 1 or not pcm.size:
        raise ValueError(f"expected mono 16 kHz audio at {path}")
    if hashlib.sha256(pcm.astype("<i2")).hexdigest() != expected:
        raise ValueError(f"PCM hash mismatch at {path}")
    start = max(0, (len(pcm) - 16000) // 2)
    clip = pcm[start:start + 16000]
    pad = 16000 - len(clip)
    return np.pad(clip.astype("float32") / 32768, (pad // 2, pad - pad // 2))


class SpeechNet(nn.Module):
    def __init__(self):
        super().__init__()
        basis = torch.fft.rfft(torch.eye(400)).T * torch.hann_window(400)
        self.register_buffer("filters", torch.cat([basis.real, basis.imag])[:, None, :])
        hz = torch.linspace(0, 8000, 201)
        mel = 2595 * torch.log10(1 + hz / 700)
        centers = torch.linspace(0, mel[-1], 42)
        self.register_buffer("bank", (1 - (mel - centers[1:-1, None]).abs() / centers[1]).relu())
        self.classifier = nn.Sequential(
            nn.Conv2d(1, 8, 5, padding=2), nn.ReLU(), nn.MaxPool2d(2),
            nn.Conv2d(8, 16, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2),
            nn.AvgPool2d((2, 4)), nn.Flatten(), nn.Linear(480, 1),
        )

    def forward(self, pcm):
        spectrum = nn.functional.conv1d(pcm[:, None, :], self.filters, stride=160)
        real, imag = spectrum.split(201, dim=1)
        log_mel = (self.bank @ (real.square() + imag.square())).clamp_min(1e-6).log()
        features = nn.functional.layer_norm(log_mel, (40, 98))
        return self.classifier(features[:, None]).flatten()


def fit(train, validation, checkpoint, epochs, seed, folder, log):
    import onnxruntime as ort

    torch.set_num_threads(1)
    torch.manual_seed(seed)
    model = SpeechNet()
    if checkpoint:
        model.load_state_dict(torch.load(checkpoint, map_location="cpu", weights_only=True))
    optimizer = torch.optim.Adam(model.parameters(), lr=0.002)
    x, y = train
    for epoch in range(epochs):
        total = 0
        for idx in torch.randperm(len(y)).split(16):
            optimizer.zero_grad()
            loss = nn.functional.binary_cross_entropy_with_logits(model(x[idx]), y[idx])
            loss.backward()
            optimizer.step()
            total += loss.item() * len(idx)
        log("train_loss", total / len(y), epoch + 1)

    model.eval()
    torch.save(model.state_dict(), folder / "model.pt")
    x, y = validation
    with torch.no_grad():
        scores = torch.cat([model(batch) for batch in x.split(16)])
    onnx = folder / "model.onnx"
    torch.onnx.export(model, x[:1], str(onnx), opset_version=17, dynamo=False,
                      input_names=["pcm"], output_names=["logit"])
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    session = ort.InferenceSession(str(onnx), options, providers=["CPUExecutionProvider"])
    value = np.concatenate([session.run(None, {"pcm": row[None]})[0] for row in x.numpy()])
    np.testing.assert_allclose(value, scores.numpy(), atol=1e-4, rtol=1e-4)
    predicted = scores >= 0
    hits = int((predicted & y.bool()).sum())
    return {
        "val_loss": nn.functional.binary_cross_entropy_with_logits(scores, y).item(),
        "val_f1": 2 * hits / int(predicted.sum() + y.sum()),
        "val_recall": hits / int(y.sum()),
        "val_precision": hits / max(1, int(predicted.sum())),
        "val_accuracy": (predicted == y).float().mean().item(),
        "onnx_checked": len(value),
        "onnx_max_error": float(np.abs(value - scores.numpy()).max()),
    }
