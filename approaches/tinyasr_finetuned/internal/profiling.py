import json
import time


class Profile:
    def __init__(self, cuda, warmup, steps, output):
        self.cuda = cuda
        self.warmup = warmup
        self.steps = steps
        self.output = output
        self.count = 0
        self.audio_seconds = 0.0
        self.external = 0
        self.sample_memory()

    def sample_memory(self):
        free, self.total = self.cuda.mem_get_info()
        self.external = max(self.external, self.total - free - self.cuda.memory_reserved())

    def after_batch(self, batch):
        self.count += 1
        if self.count == self.warmup:
            self.cuda.synchronize()
            self.sample_memory()
            self.started = time.perf_counter()
        if self.count <= self.warmup:
            return
        self.audio_seconds += sum(cut.duration for cut in batch["supervisions"]["cut"])
        if self.count == self.steps:
            self.cuda.synchronize()
            elapsed = time.perf_counter() - self.started
            self.sample_memory()
            peak = self.cuda.max_memory_reserved() + self.external
            result = dict(audio_seconds=self.audio_seconds, elapsed_seconds=elapsed,
                          peak_mib=peak / 2**20, total_mib=self.total / 2**20,
                          gpu=self.cuda.get_device_name())
            self.output.write_text(json.dumps(result))
            raise SystemExit(0)
