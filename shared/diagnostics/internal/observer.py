from contextlib import ExitStack, contextmanager
from functools import partial

import torch


def _effective_rank(frames):
    if not frames.numel():
        return 0.
    singular = torch.linalg.svdvals(frames)
    total = singular.sum()
    if not total:
        return 0.
    return torch.special.entr(singular / total).sum().exp().item()


def _cka(left, right):
    denominator = (left.T @ left).norm() * (right.T @ right).norm()
    return ((left.T @ right).square().sum() / denominator).item() if denominator else 0.


def _norm(tensors):
    return sum(t.double().square().sum().item() for t in tensors) ** .5


def _capture_gradient(row, layout, mask, gradient):
    data = gradient if layout == "BTC" else gradient.transpose(1, 2)
    row["output_gradient_norm"] = _norm([data.detach()[mask]])


class _Session:
    def __init__(self, modules, schedule):
        self.modules = modules
        self.schedule = set(schedule)
        self.rows = []
        self.active = False
        self.snapshots = {}
        self.gradient_hooks = ExitStack()

    def start(self, step, lengths):
        self.active = step in self.schedule
        self.step = step
        self.lengths = lengths
        self.frames = {}
        self.current = {}
        self.snapshots.clear()

    @torch.no_grad()
    def capture(self, name, layout, module, inputs, output):
        if not self.active:
            return
        if isinstance(output, tuple):
            output = output[0]
        data = output if layout == "BTC" else output.transpose(1, 2)
        lengths = torch.as_tensor(self.lengths, device=data.device)
        if (lengths.shape != (data.size(0),) or lengths.is_floating_point()
                or (lengths < 0).any() or (lengths > data.size(1)).any()):
            raise ValueError("Expected one valid frame count per example")
        mask = torch.arange(data.size(1), device=data.device) < lengths[:, None]
        values = data.detach()[mask].float()
        self.frames[name] = values - values.mean(dim=0) if values.numel() else values
        row = dict(step=self.step, layer=name, effective_rank=_effective_rank(values),
                   activation_norm=values.norm(dim=1).mean().item() if values.numel() else 0.)
        if output.requires_grad:
            hook = partial(_capture_gradient, row, layout, mask)
            self.gradient_hooks.enter_context(output.register_hook(hook))
        self.current[name] = row
        self.rows.append(row)
        first = next(iter(self.modules))
        if first in self.frames:
            for key in self.frames if name == first else (name,):
                self.current[key]["cka"] = _cka(self.frames[first], self.frames[key])

    @torch.no_grad()
    def before_step(self):
        if not self.active:
            return
        self.active = False
        self.frames.clear()
        for name, row in self.current.items():
            params = list(self.modules[name].parameters())
            row["gradient_norm"] = _norm(p.grad for p in params if p.grad is not None)
            row["weight_norm"] = _norm(params)
            self.snapshots[name] = [(p, p.clone()) for p in params]

    @torch.no_grad()
    def after_step(self):
        for name, snapshot in self.snapshots.items():
            row = self.current[name]
            change = _norm(p - old for p, old in snapshot)
            row["update_norm"] = change
            row["update_ratio"] = change / row["weight_norm"] if row["weight_norm"] else 0.
        self.snapshots.clear()


@contextmanager
def observe(model, layers, schedule):
    modules = {name: model.get_submodule(name) for name in layers}
    session = _Session(modules, schedule)
    with ExitStack() as stack, session.gradient_hooks:
        for name, layout in layers.items():
            if layout not in {"BTC", "BCT"}:
                raise ValueError("Expected BTC or BCT")
            hook = partial(session.capture, name, layout)
            stack.enter_context(modules[name].register_forward_hook(hook))
        yield session
