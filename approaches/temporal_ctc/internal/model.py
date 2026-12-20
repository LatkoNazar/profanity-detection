import sys
from pathlib import Path

from torch import nn


class TemporalHead(nn.Module):
    def __init__(self, width, alphabet):
        super().__init__()
        self.project = nn.Sequential(nn.LayerNorm(width), nn.Linear(width, 256), nn.GELU())
        self.context = nn.Sequential(nn.ConstantPad1d((4, 0), 0), nn.Conv1d(256, 256, 5, groups=256))
        self.output = nn.Linear(256, len(alphabet))

    def forward(self, inputs):
        hidden = self.project(inputs)
        context = self.context(hidden.transpose(-1, -2)).transpose(-1, -2)
        return self.output(hidden + context)


if __name__ == "__main__":
    from approaches.direct_ctc.facade import run_head

    run_head(*map(Path, sys.argv[1:]), factory=TemporalHead)
