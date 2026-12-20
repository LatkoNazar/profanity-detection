import sys
from pathlib import Path

import torch
from torch import nn


class TransformerHead(nn.Module):
    def __init__(self, width, alphabet):
        super().__init__()
        self.project = nn.Sequential(nn.LayerNorm(width), nn.Linear(width, 104))
        self.block = nn.TransformerEncoderLayer(
            d_model=104, nhead=4, dim_feedforward=192, dropout=0,
            activation="gelu", batch_first=True, norm_first=True,
        )
        self.output = nn.Sequential(nn.LayerNorm(104), nn.Linear(104, len(alphabet)))

    def forward(self, inputs):
        positions = torch.arange(inputs.size(-2), device=inputs.device)
        distance = positions[:, None] - positions
        mask = (distance < 0) | (distance > 4)
        hidden = self.block(self.project(inputs), src_mask=mask)
        return self.output(hidden)


if __name__ == "__main__":
    from approaches.direct_ctc.facade import run_head

    run_head(*map(Path, sys.argv[1:]), factory=TransformerHead)
