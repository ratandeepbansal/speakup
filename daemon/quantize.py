"""Make the int8 copy of Supertonic's vector estimator.

The reader runs this in a child process (`python -I quantize.py SRC.onnx DST_DIR`), so
the conversion's memory, about 1 GB for a moment, goes back to the system when it ends.

Only the vector estimator is converted: it does most of the work (it runs `steps` times
per sentence) and sounds the same in int8. The vocoder does not (in int8 its output is
only noise), so it always stays at full precision.

The result is written like the memory-mapped copy: DST_DIR/onnx/vector_estimator.onnx
with its weights in vector_estimator.onnx.data beside it, unoptimised, so the bytes are
the same on every machine and can be pinned in int8.sha256.
"""
import sys, tempfile
from pathlib import Path

NAME = "vector_estimator.onnx"


def quantize(src, dst_dir):
    import onnxruntime as ort
    from onnxruntime.quantization import QuantType, quantize_dynamic
    out = Path(dst_dir) / "onnx"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dst_dir) as tmp:
        packed = Path(tmp) / NAME
        quantize_dynamic(str(src), str(packed), weight_type=QuantType.QUInt8, per_channel=False,
                         op_types_to_quantize=["MatMul", "Gemm", "Conv"])
        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
        opts.optimized_model_filepath = str(out / NAME)
        opts.add_session_config_entry("session.optimized_model_external_initializers_file_name", NAME + ".data")
        opts.add_session_config_entry("session.optimized_model_external_initializers_min_size_in_bytes", "1024")
        ort.InferenceSession(str(packed), sess_options=opts, providers=["CPUExecutionProvider"])


if __name__ == "__main__":
    quantize(sys.argv[1], sys.argv[2])
