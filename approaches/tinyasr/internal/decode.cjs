const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { gunzipSync } = require("node:zlib");

const read = name => readFileSync(join(process.argv[2], name));
const wasm = new WebAssembly.Module(read("tinyasr.wasm"));
const asr = new WebAssembly.Instance(wasm, { env: { now: () => performance.now() / 1000 } }).exports;
const decoder = new TextDecoder();

function put(data) {
    const ptr = asr.tinyasr_alloc(data.length);
    new Uint8Array(asr.memory.buffer).set(data, ptr);
    return [ptr, data.length];
}

function text(ptr) {
    const bytes = new Uint8Array(asr.memory.buffer);
    return decoder.decode(bytes.subarray(ptr, bytes.indexOf(0, ptr)));
}

const error = asr.tinyasr_alloc(256);
const model = asr.tinyasr_load(
    ...put(gunzipSync(readFileSync(process.argv[3]))),
    ...put(gunzipSync(read("silero_vad.onnx.gz"))),
    error, 256
);
if (!model) throw new Error(text(error));
const [languages] = put(Buffer.from("uk,ru\0"));
const samples = 16000;
const size = samples * Float32Array.BYTES_PER_ELEMENT;
const pcm = asr.tinyasr_alloc(size);

function decode(clip) {
    new Uint8Array(asr.memory.buffer).set(clip, pcm);
    const file = asr.tinyasr_file_new(model, languages, 1);
    if (!file) throw new Error("TinyASR file initialization failed");
    asr.tinyasr_file_push(file, pcm, samples);
    asr.tinyasr_file_finish(file);
    const words = [];
    for (let ptr; (ptr = asr.tinyasr_file_next(file));) {
        for (const word of JSON.parse(text(ptr))) words.push(word.text);
    }
    asr.tinyasr_file_free(file);
    return words.join(" ");
}

const input = readFileSync(0);
const transcripts = [];
for (let i = 0; i < input.length; i += size) {
    transcripts.push(decode(input.subarray(i, i + size)));
}
process.stdout.write(JSON.stringify(transcripts));
