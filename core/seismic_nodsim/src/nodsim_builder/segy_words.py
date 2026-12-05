"""Read fixed-length, big-endian IBM-float SEG-Y rev 1 files from the Yingmai delivery."""
from pathlib import Path
import math
import struct

import numba
import numpy as np


# The high byte contains the sign and base-16 exponent. The 24-bit mantissa
# and its product with this power of two are both exactly representable in float64.
IBM_FACTORS = np.array([
    math.ldexp(-1.0 if high_byte & 128 else 1.0, 4 * ((high_byte & 127) - 64) - 24)
    for high_byte in range(256)
])


@numba.njit(cache=True, nogil=True)
def _decode(trace_records, factors):
    trace_count, record_size = trace_records.shape
    sample_count = (record_size - 240) // 4
    samples = np.empty((trace_count, sample_count), dtype=np.float64)
    for trace in range(trace_count):
        for k in range(sample_count):
            offset = 240 + 4 * k
            mantissa = ((int(trace_records[trace, offset + 1]) << 16)
                        | (int(trace_records[trace, offset + 2]) << 8)
                        | int(trace_records[trace, offset + 3]))
            samples[trace, k] = mantissa * factors[trace_records[trace, offset]]
    return samples


def iter_trace_blocks(path, start_trace=0, stop_trace=None, block_traces=8192):
    """Yield (first trace index, unmodified headers as bytes array, float64 samples).

    Trace indices are zero-based, stop_trace is exclusive. A single Inline or
    a short trace interval can be read by supplying its bounds in file order.
    """
    path = Path(path)
    with path.open('rb') as stream:
        header = stream.read(3600)
        if len(header) != 3600:
            raise ValueError(f'Truncated SEG-Y file header: {path}')
        format_code = struct.unpack_from('>H', header, 3224)[0]
        revision, fixed_length, extended_headers = struct.unpack_from('>HHh', header, 3500)
        if (format_code, revision, fixed_length, extended_headers) != (1, 0x0100, 1, 0):
            raise ValueError(f'Unsupported SEG-Y layout: {path}')
        sample_count = struct.unpack_from('>H', header, 3220)[0]
        record_size = 240 + 4 * sample_count
        trace_count, remainder = divmod(path.stat().st_size - 3600, record_size)
        if not sample_count or remainder:
            raise ValueError(f'File size inconsistent with trace layout: {path}')
        stop = trace_count if stop_trace is None else stop_trace
        if not 0 <= start_trace <= stop <= trace_count or block_traces < 1:
            raise ValueError('Invalid trace range or block size')
        stream.seek(3600 + start_trace * record_size)
        for first in range(start_trace, stop, block_traces):
            count = min(block_traces, stop - first)
            raw = stream.read(count * record_size)
            if len(raw) != count * record_size:
                raise EOFError(f'Truncated trace block at {first}: {path}')
            traces = np.frombuffer(raw, dtype=np.uint8).reshape(count, record_size)
            yield first, traces[:, :240], _decode(traces, IBM_FACTORS)
