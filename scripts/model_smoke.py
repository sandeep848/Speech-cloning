"""Actual-model release gate. Run only on a provisioned trusted inference host."""
import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import random
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from models import MODEL_IDS, generate_audio
from evaluator import Evaluator


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, default=Path('model-smoke.json'))
    args = parser.parse_args()
    audio_path = os.getenv('SMOKE_REFERENCE_AUDIO')
    text_path = os.getenv('SMOKE_REFERENCE_TEXT')
    if not audio_path or not text_path:
        raise SystemExit('Set SMOKE_REFERENCE_AUDIO and SMOKE_REFERENCE_TEXT to consented reference files.')
    reference = Path(audio_path)
    transcript_file = Path(text_path)
    if not reference.is_file() or not transcript_file.is_file():
        raise SystemExit('Both reference files must exist on the machine running the smoke test.')
    transcript = transcript_file.read_text(encoding='utf-8').strip()
    if not transcript:
        raise SystemExit('The reference transcript is empty.')

    import torch

    device = torch.device(os.environ.setdefault('MODEL_DEVICE', 'cuda:0'))
    if device.type != 'cuda' or not torch.cuda.is_available():
        raise SystemExit('Model release validation requires a CUDA GPU and a CUDA-enabled PyTorch install.')
    try:
        torch.empty(1, device=device)
    except (RuntimeError, ValueError) as exc:
        raise SystemExit(f'Cannot initialize {device}: {exc}') from exc
    seed = 42
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)
    report = {
        'commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
        'python': platform.python_version(), 'platform': platform.platform(), 'seed': seed,
        'timestamp': time.time(), 'device': str(device),
        'gpu': torch.cuda.get_device_name(device),
        'reference_sha256': hashlib.sha256(reference.read_bytes()).hexdigest(),
        'dependencies': {d.metadata['Name']: d.version for d in importlib.metadata.distributions()},
        'records': [], 'passed': False,
    }
    try:
        with tempfile.TemporaryDirectory(prefix='studio-smoke-') as directory:
            for model in MODEL_IDS:
                for repetition in range(2):
                    torch.cuda.reset_peak_memory_stats(device)
                    start = time.perf_counter()
                    output = Path(directory) / f'{model}-{repetition}.wav'
                    generate_audio(model, 'Hallo Welt. Dies ist ein Funktionstest.', reference, transcript, output)
                    samples, rate = sf.read(output)
                    if rate <= 0 or samples.size == 0 or not np.isfinite(samples).all() or not np.any(samples):
                        raise RuntimeError(f'{model} returned invalid or silent audio')
                    report['records'].append({
                        'model': model, 'repetition': repetition, 'sample_rate': rate,
                        'duration_s': len(samples) / rate, 'elapsed_s': time.perf_counter() - start,
                        'sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
                        'process_peak_rss_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                        'cuda_peak_allocated_bytes': torch.cuda.max_memory_allocated(device),
                        '_output': str(output),
                    })
            evaluator = Evaluator()
            required = {'wer', 'cer', 'ecapa_similarity', 'scoreq', 'dnsmos_sig', 'dnsmos_bak', 'dnsmos_ovrl', 'rtf', 'prosody_similarity', 'loudness_diff_db'}
            for record in report['records']:
                values = evaluator.evaluate(record['_output'], str(reference),
                                            'Hallo Welt. Dies ist ein Funktionstest.', record['elapsed_s'])
                record['metrics'] = {name: float(value) for name, value, _ in values}
                record['metric_errors'] = dict(evaluator.errors)
                if not required.issubset(record['metrics']) or evaluator.errors:
                    raise RuntimeError('Required real-model evaluation metrics unavailable')
                if not all(np.isfinite(value) for value in record['metrics'].values()):
                    raise RuntimeError('Nonfinite evaluation value')
            report['passed'] = True
    finally:
        for record in report['records']:
            record.pop('_output', None)
        args.report.write_text(json.dumps(report, indent=2, allow_nan=False))
    print(args.report)


if __name__ == '__main__':
    main()
