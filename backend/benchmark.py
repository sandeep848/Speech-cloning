"""Multi-text CPU vs GPU TTS benchmark test script; generates audios, calculates all metrics, and logs system.json."""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import os
import platform
import statistics
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent / '.env', override=False)

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import models as model_mgr
from models import MODEL_IDS, _request_language, generate_audio, get_engine, get_timing
from doctor import reference_diagnostics
from evaluator import Evaluator
from system_profile import collect_profile, save_report

SCRIPTS = {
    'German': [
        # 5 Small Scripts
        'Hallo, willkommen im Studio! Heute testen wir eine klare, natürliche Stimme.',
        'Dr. Müller kommt um zehn Uhr, und der Preis beträgt 1,85 Euro.',
        'Können Sie mir bitte sagen, wann der nächste Zug nach München abfährt?',
        'Das Wetter bleibt am Wochenende sonnig, bei milden 22 Grad.',
        'Vielen Dank für Ihren Anruf, wir helfen Ihnen gerne sofort weiter.',
        # 5 Medium Scripts
        'Guten Tag! Mein Name ist Thomas, und ich wohne in Berlin. Jeden Morgen trinke ich einen heißen Kaffee, bevor ich mit der U-Bahn pünktlich ins Büro fahre.',
        'Im Jahr 1980 wurden über 65.000 Wohnungen gefördert. Die aktuellen Messwerte zeigen eine Latenz von 240 Millisekunden, bei gleichzeitig sehr hoher Klangqualität.',
        'In einem kleinen Dorf, umgeben von dichten Wäldern und sanften Bergen, lebte einst ein weiser Erzähler. Seine Geschichten brachten Menschen aus allen Richtungen zusammen.',
        'Für das traditionelle Rezept benötigen wir 250 Gramm Mehl, drei frische Eier und eine Prise Salz. Danach rühren wir langsam warme Milch und geschmolzene Butter unter.',
        'Die künstliche Intelligenz verändert die moderne Sprachverarbeitung grundlegend, weil neuronale Netze feinste Nuancen erlernen. Dadurch klingen Pausen, Betonung und Sprachmelodie deutlich natürlicher.',
        # 5 Long Scripts
        'Guten Tag! Mein Name ist Thomas, und ich wohne in Berlin. Jeden Tag stehe ich um sieben Uhr auf, trinke einen Kaffee und esse ein frisches Brötchen mit Käse zum Frühstück. Danach fahre ich mit der U-Bahn zur Arbeit, wo ich von acht bis siebzehn Uhr im Büro tätig bin. Am Abend koche ich gerne für meine Familie, oder lese in Ruhe ein spannendes Buch.',
        'Am Samstagvormittag gehe ich besonders gerne auf den Hauptmarkt in Nürnberg, der für seine lebendige Atmosphäre und die Vielzahl an Angeboten bekannt ist. Dort gibt es unzählige Stände, die frisches Obst und Gemüse aus der Region anbieten, sowie eine breite Auswahl an Spezialitäten. Ich genieße es, durch die Gassen zu schlendern, die bunten Farben zu sehen und das Aroma der Gewürze wahrzunehmen.',
        'Nach meinem Marktbesuch gönne ich mir meistens einen heißen Kaffee in einem kleinen, gemütlichen Café in der historischen Altstadt. Es ist der perfekte Ort, um vom hektischen Alltag abzuschalten, sich zu entspannen und ein gutes Buch zu lesen. Die Atmosphäre dort ist herzlich und einladend, und ich liebe es, die Zeit mit einer Tasse Kaffee und einer fesselnden Geschichte zu verbringen.',
        'Am Nachmittag mache ich oft einen langen Spaziergang entlang der Pegnitz, dem malerischen Fluss, der ruhig durch die Stadt fließt. Die friedliche Umgebung und die sanften Geräusche des Wassers helfen mir, neue Energie zu tanken und den Kopf frei zu bekommen. Ich beobachte die Enten auf dem Wasser, lasse meine Gedanken schweifen und genieße die Schönheit der Natur mitten in der Stadt.',
        'Eine überzeugende Sprachsynthese erfordert nicht nur eine exakte Aussprache einzelner Wörter, sondern auch ein natürliches Rhythmusgefühl über mehrere Absätze hinweg. Wenn ein Modell Kommas mit einer kurzen Atempause berücksichtigt und am Satzende sauber abschließt, entsteht ein harmonischer Hörfluss. So lassen sich selbst komplexe technische Berichte, Nachrichten oder literarische Texte angenehm und ermüdungsfrei anhören.',
    ],
    'English': [
        # 5 Small Scripts
        'Hello, welcome to the studio! Today we test a clear, natural voice.',
        'Dr. Miller arrives at ten, and the price is 1.85 euros.',
        'Could you please tell me when the next train to Munich departs?',
        'The weather will stay sunny this weekend, with a mild 22 degrees.',
        'Thank you for calling today, we are happy to help you right away.',
        # 5 Medium Scripts
        'Good morning! My name is Thomas, and I live in Berlin. Every morning I drink a hot cup of coffee, before taking the underground train to my office on time.',
        'In the year 1980, over 65,000 apartments were subsidized. The latest measurements show a latency of 240 milliseconds, combined with very high acoustic clarity.',
        'In a small village, surrounded by dense forests and gentle mountains, there once lived a wise storyteller. His tales brought people from all directions together.',
        'For this traditional recipe, we need 250 grams of flour, three fresh eggs, and a pinch of salt. After that, we slowly stir in warm milk and melted butter.',
        'Artificial intelligence is transforming modern speech processing fundamentally, because neural networks learn subtle nuances. As a result, pauses, emphasis, and intonation sound far more natural.',
        # 5 Long Scripts
        "Good morning! My name is Thomas, and I live in Berlin. Every day I wake up at seven o'clock, drink a coffee, and have fresh bread with cheese for breakfast. After that, I take the train to work, where I spend my day in the office from eight until five. In the evening, I enjoy cooking dinner for my family, or reading an engaging book in peace.",
        'On Saturday mornings, I especially enjoy visiting the main market in Nuremberg, which is well known for its lively atmosphere and wide variety of goods. There are countless stalls offering fresh fruit and vegetables from the region, along with a broad selection of local specialties. I love strolling through the lanes, admiring the bright colors, and taking in the aroma of the spices.',
        'After visiting the market, I usually treat myself to a hot coffee in a small, cozy café in the historic old town. It is the perfect place to step away from the busy routine, relax, and read a good book. The atmosphere there is warm and welcoming, and I truly enjoy spending my time with a fresh cup of coffee and a captivating story.',
        'In the afternoon, I often take a long walk along the Pegnitz, the picturesque river that flows calmly through the city. The peaceful surroundings and the gentle sound of the water help me recharge and clear my mind. I watch the ducks swimming on the water, let my thoughts wander freely, and appreciate the beauty of nature right in the middle of the city.',
        'Convincing speech synthesis requires not only accurate pronunciation of individual words, but also a natural sense of rhythm across multiple paragraphs. When a model respects commas with a brief breathing pause and finishes each sentence cleanly, it creates a smooth listening experience. This makes even complex technical reports, news broadcasts, or literary passages pleasant and effortless to follow.',
    ],
}


def _switch_model_device(device_label: str) -> str:
    """Configure target device ('cpu' or 'cuda:0') and clear cached engines so models reload on that device."""
    import torch
    if device_label == 'gpu':
        if not torch.cuda.is_available():
            raise RuntimeError('CUDA GPU is not available in this environment')
        target = 'cuda:0'
    else:
        target = 'cpu'
    os.environ['MODEL_DEVICE'] = target
    for mid in list(model_mgr._engines.keys()):
        model_mgr._engines.pop(mid, None)
        model_mgr._states[mid] = 'idle'
    for adapter in model_mgr.ADAPTERS.values():
        if hasattr(adapter, '_engine'):
            adapter._engine = None
        for cache_attr in ('_prompt_cache', '_latent_cache', '_spk_cache'):
            cache_obj = getattr(adapter, cache_attr, None)
            if hasattr(cache_obj, 'clear'):
                cache_obj.clear()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return target


def metric_statistics(records: list[dict], model: str, device: str | None = None) -> dict:
    rows = [
        r for r in records
        if r.get("model") == model
        and (device is None or r.get("device") == device)
        and "metrics" in r
    ]
    keys = {key for row in rows for key in row["metrics"]}
    result = {}
    for key in keys:
        values = sorted(row["metrics"][key] for row in rows
                        if key in row["metrics"] and math.isfinite(row["metrics"][key]))
        if values:
            result[key] = {"n": len(values), "median": statistics.median(values),
                           "mean": statistics.mean(values), "min": values[0], "max": values[-1],
                           "p95_nearest_rank": values[math.ceil(.95 * len(values)) - 1]}
    return result


def compare_cpu_gpu(records: list[dict], models_list: list[str]) -> dict:
    """Compare CPU vs GPU generation time, RTF, and speedup across all text entries for each model."""
    comparison = {}
    for model in models_list:
        cpu_rows = [r for r in records if r.get("model") == model and r.get("device") == "cpu" and "elapsed" in r]
        gpu_rows = [r for r in records if r.get("model") == model and r.get("device") == "gpu" and "elapsed" in r]
        entry: dict = {}
        if cpu_rows:
            entry["cpu_median_s"] = round(statistics.median(r["elapsed"] for r in cpu_rows), 4)
            entry["cpu_mean_s"] = round(statistics.mean(r["elapsed"] for r in cpu_rows), 4)
            cpu_rtfs = [r["metrics"]["rtf"] for r in cpu_rows if "metrics" in r and "rtf" in r["metrics"]]
            if cpu_rtfs:
                entry["cpu_median_rtf"] = round(statistics.median(cpu_rtfs), 4)
        if gpu_rows:
            entry["gpu_median_s"] = round(statistics.median(r["elapsed"] for r in gpu_rows), 4)
            entry["gpu_mean_s"] = round(statistics.mean(r["elapsed"] for r in gpu_rows), 4)
            gpu_rtfs = [r["metrics"]["rtf"] for r in gpu_rows if "metrics" in r and "rtf" in r["metrics"]]
            if gpu_rtfs:
                entry["gpu_median_rtf"] = round(statistics.median(gpu_rtfs), 4)
        def trial_key(row):
            return row.get("language"), row["script_index"], row.get("repetition", 0)

        cpu_trials = {trial_key(row): row["elapsed"] for row in cpu_rows if "script_index" in row}
        gpu_trials = {trial_key(row): row["elapsed"] for row in gpu_rows if "script_index" in row}
        paired = cpu_trials.keys() & gpu_trials.keys()
        entry["paired_trials"] = len(paired)
        entry["unpaired_cpu_trials"] = len(cpu_trials) - len(paired)
        entry["unpaired_gpu_trials"] = len(gpu_trials) - len(paired)
        if paired:
            matched_cpu = statistics.median(cpu_trials[key] for key in paired)
            matched_gpu = statistics.median(gpu_trials[key] for key in paired)
            if matched_gpu > 0:
                entry["speedup_x"] = round(matched_cpu / matched_gpu, 2)
                entry["time_saved_s"] = round(matched_cpu - matched_gpu, 4)
        if "speedup_x" not in entry:
            entry["note"] = "Speedup needs matching CPU and GPU trials"
        comparison[model] = entry
    return comparison


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--language', choices=SCRIPTS, default='German')
    parser.add_argument('--reference', type=Path, default=Path(__file__).parent / 'reference/reference.wav')
    parser.add_argument('--transcript', type=Path, default=Path(__file__).parent / 'reference/reference.txt')
    parser.add_argument('--models', nargs='+', choices=MODEL_IDS, default=list(MODEL_IDS))
    parser.add_argument('--devices', nargs='+', choices=('cpu', 'gpu'), default=['gpu', 'cpu'])
    parser.add_argument('--texts', nargs='+', default=None, help='Custom text entries (defaults to SCRIPTS[language])')
    parser.add_argument('--repetitions', type=int, default=1)
    parser.add_argument('--output', type=Path, default=Path(__file__).parent / 'data/benchmarks')
    parser.add_argument('--system-json', type=Path, default=ROOT_DIR / 'system.json',
                        help='Path to write system configuration JSON report')
    args = parser.parse_args()
    if args.repetitions < 1:
        parser.error('--repetitions must be positive')
    if not args.reference.is_file() or not args.transcript.is_file():
        parser.error('Provide a reference WAV and its exact nonempty transcript')
    transcript = args.transcript.read_text(encoding='utf-8').strip()
    if not args.reference.is_file() or not transcript:
        parser.error('Provide a reference WAV and its exact nonempty transcript')

    # Check and log system configuration to system.json
    sys_profile = collect_profile()
    save_report(args.system_json, sys_profile)
    print(f"[system] Logged system configuration to {args.system_json}", flush=True)

    texts = args.texts if args.texts else SCRIPTS[args.language]
    run_dir = args.output / time.strftime('%Y%m%d-%H%M%S')
    run_dir.mkdir(parents=True, exist_ok=True)
    import torch
    report = {'python': platform.python_version(), 'torch': torch.__version__,
              'gpu': torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
              'language': args.language,
              'texts': texts,
              'devices': list(dict.fromkeys(args.devices)),
              'system_json': str(args.system_json),
              'reference_sha256': hashlib.sha256(args.reference.read_bytes()).hexdigest(),
              'transcript_sha256': hashlib.sha256(transcript.encode()).hexdigest(),
              'settings': {k: v for k, v in os.environ.items()
                           if k.startswith(('QWEN_', 'XTTS_', 'COSY_'))
                           or k in ('MODEL_DEVICE', 'MAX_INTERNAL_PAUSE_MS', 'SPEECH_RATE',
                                    'COMMA_PAUSE_MS', 'SENTENCE_PAUSE_MS', 'SPLIT_ON_COMMA',
                                    'PARAGRAPH_PAUSE_MS', 'CONTINUATION_PAUSE_MS')},
              'reference_diagnostics': reference_diagnostics(args.reference),
              'warmups': {}, 'records': [], 'summary': {}, 'by_device': {},
              'cpu_vs_gpu': {}, 'statistics': {}}
    token = _request_language.set(args.language)
    try:
        for device_label in dict.fromkeys(args.devices):
            if device_label == 'gpu' and not torch.cuda.is_available():
                for model in args.models:
                    report['records'].append({
                        'model': model, 'device': 'gpu', 'status': 'unavailable',
                        'error': 'CUDA GPU not available'
                    })
                continue
            target_dev = _switch_model_device(device_label)
            for model in args.models:
                warmup_key = f'{model}:{device_label}'
                try:
                    if device_label == 'gpu':
                        torch.cuda.synchronize()
                    load_started = time.perf_counter()
                    get_engine(model)
                    if device_label == 'gpu':
                        torch.cuda.synchronize()
                    load_seconds = time.perf_counter() - load_started
                    warmup_started = time.perf_counter()
                    generate_audio(model, texts[0], args.reference,
                                   transcript, run_dir / f'{model}-{device_label}-warmup.wav')
                    if device_label == 'gpu':
                        torch.cuda.synchronize()
                    report['warmups'][warmup_key] = {
                        'device': target_dev,
                        'load_s': round(load_seconds, 4),
                        'first_generation_s': round(time.perf_counter() - warmup_started, 4),
                    }
                    for script_id, text in enumerate(texts):
                        for repetition in range(args.repetitions):
                            output = run_dir / f'{model}-{device_label}-{script_id}-{repetition}.wav'
                            if device_label == 'gpu':
                                torch.cuda.synchronize()
                            started = time.perf_counter()
                            generate_audio(model, text, args.reference, transcript, output,
                                           job_id=f'{model}-{device_label}-{script_id}-{repetition}',
                                           batch_id=run_dir.name, log_csv=True)
                            if device_label == 'gpu':
                                torch.cuda.synchronize()
                            elapsed = time.perf_counter() - started
                            report['records'].append({
                                'model': model,
                                'device': device_label,
                                'script_index': script_id,
                                'repetition': repetition,
                                'language': args.language,
                                'script': text,
                                'audio': str(output),
                                'elapsed': round(elapsed, 4),
                                'first_audio_ms': get_timing(output, 'first_audio_ms'),
                            })
                except Exception as exc:
                    report['records'].append({'model': model, 'device': device_label, 'error': str(exc)})
                (run_dir / 'results.json').write_text(json.dumps(report, indent=2), encoding='utf-8')

        # Load evaluation models after all timed synthesis to avoid GPU/CPU contention.
        evaluator = Evaluator()
        for row in report['records']:
            if 'audio' not in row:
                continue
            row['metrics'] = {k: round(float(v), 4) for k, v, _ in evaluator.evaluate(
                row['audio'], str(args.reference), row['script'], row['elapsed'],
                ttft_ms=row.get('first_audio_ms'))}
            row['metric_errors'] = dict(evaluator.errors)

        for model in args.models:
            stats = metric_statistics(report['records'], model)
            report['statistics'][model] = stats
            report['summary'][model] = {key: value['median'] for key, value in stats.items()}
            report['by_device'][model] = {}
            for device_label in dict.fromkeys(args.devices):
                d_stats = metric_statistics(report['records'], model, device=device_label)
                if d_stats:
                    report['by_device'][model][device_label] = {
                        key: value['median'] for key, value in d_stats.items()
                    }
        report['cpu_vs_gpu'] = compare_cpu_gpu(report['records'], list(args.models))
        sys_profile['benchmarks'] = report['records']
        sys_profile['comparison'] = report['cpu_vs_gpu']
        save_report(args.system_json, sys_profile)

    finally:
        _request_language.reset(token)
        (run_dir / 'results.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(f"[benchmark] Results saved to: {run_dir / 'results.json'}")
    print(f"[benchmark] CPU vs GPU comparison: {json.dumps(report['cpu_vs_gpu'], indent=2)}")


if __name__ == '__main__':
    main()
