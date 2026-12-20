from .sources import digest


FROZEN = {
    "runs/label_audit_019/stock.jsonl": "5029967d4a6afe2033cef6225a3fa400ce4542819a362218d5b99f1de6dbbbd7",
    "runs/dataset_v2/combined.jsonl": "f3c1cc2462982509dbfb16bc617e8cdc19dfd60f8d508562116253d452db5c69",
    "runs/dataset_v2/windows.jsonl": "8b7514f64ee1243c1977ea8c082f202e23c1409ef736ec8dc5f9ad03e8fc7bc9",
    "runs/dataset_v2/sources.json": "27bc93229c1aadfb2ac7588bc5e36b13700483f171767b23d7da529978a0ee38",
    "runs/direct007/validation.json": "c1d8b0f5711994656b3e1771dd787c90acca431bd45bd2b5b7c67f60b30630db",
    "runs/direct018/dev/manifest.json": "e2ef4b72f5d1aacb9739911ced502824b80898b871a2a27df46c2ca3304fa15e",
    "runs/edge_probe/windows.jsonl": "f7d24a3a3eccd03e750e4866f348f2efefb5887cb0bd7698d684fc77c4be30e2",
    "runs/luna02/input/source.jsonl": "660ec84f400226ac38a50f061795b168b671136865acb7bed9f033e48e706f19",
    "runs/label_audit_018/phrases.csv": "f1dfdf92373b1c35672270e719bbc967121012fbcf0359840a52a792e264d054",
    "runs/tinyasr/tinyasr.wasm": "248e159af2ef58c7fbfa7f6258520de76e2c7c246389df0bbe48373ec403c9d3",
    "runs/tinyasr/silero_vad.onnx.gz": "4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13",
    "runs/tinyasr/en-ru-uk.tzf.gz": "5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53",
    "data/corpus/discovery02/manifest.jsonl": "aa505e0ddd9378e7c23338e23e078beff5984d54b5b8c7e25d743a310a81789e",
    "data/corpus/discovery02/asr.jsonl": "855d6973634e33cb24648a5431efc1c0b0e06c425032b5c13ee296cad0c9bba9",
    "data/experiment/research01-full/dev.jsonl": "0a60502fae890f9a2da1b322ab01b0bed96a0f29f45c29e68beaffa79f099c54",
    "data/experiment/manifest.csv": "7b261c6ceb20f8435298b479a1dda7bb972ddfdbcc39823ac529295d20c3e92e",
    "data/experiment/provenance.json": "072aaf8d93442183351cfcd5c11549b2fdda1fbd1c191f4b53d1d31a48d411b5",
    "data/experiment/balanced/manifest.csv": "d132fbabf01b227f18d93fa44e073c3cc7d3efaba8fb4d8554d8071cc564dc95",
    "data/experiment/balanced/provenance.json": "28f72a990e4702025d4275d901397260d82debc1c50279fa397b181e97ba641b",
    "runs/direct015/9f46bd1bb1704b56838c1ffe01b198a5/results/epoch-0.json": "4e5edda003c2664b0c53449aeec20c943461e76b5d8c58c26fd5f78d6e37061c",
    "runs/direct015/9f46bd1bb1704b56838c1ffe01b198a5/results/epoch-1.json": "486d1f82c3fe7ced6c97a44dea39ed1690b61b2a966b75066501d59b103b9959",
    "runs/direct015/9f46bd1bb1704b56838c1ffe01b198a5/results/epoch-2.json": "d7b32da797b0a555f1934cd0024bd055b195fbe3ebada70825a1013d79590cdc",
    "runs/direct015/9f46bd1bb1704b56838c1ffe01b198a5/results/epoch-3.json": "4aa2b1f295c1d65ab076d1f760ed9c8862dbd406aa4e5d566e3ad50046f8e023",
    "runs/direct015/9f46bd1bb1704b56838c1ffe01b198a5/results/epoch-4.json": "1b06863d8aef2f559860e96afc56af7cddce80d011a0b90d9fc641ac4c795c84",
}


def verify(root):
    for name, expected in FROZEN.items():
        if digest(root / name) != expected:
            raise ValueError(f"changed snapshot {name}")
