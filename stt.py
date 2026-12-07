"""Speech-to-text adapter. Replace or extend `transcribe` to plug in another engine.

Vosk is optional. Set VOSK_MODEL_PATH to an unpacked Vosk model folder, install
`vosk`, and make sure `ffmpeg` is on PATH. Nothing is invented: if no engine is
available the app falls back to a manual transcript.
"""
import json
import os
import shutil
import subprocess
import tempfile
import wave


def status():
    path = os.environ.get('VOSK_MODEL_PATH', '')
    if not path:
        return {'available': False, 'engine': None, 'reason': 'VOSK_MODEL_PATH is not set.'}
    if not os.path.isdir(path):
        return {'available': False, 'engine': None, 'reason': 'VOSK_MODEL_PATH does not point to a folder.'}
    try:
        import vosk  # noqa: F401
    except ImportError:
        return {'available': False, 'engine': None, 'reason': 'The vosk package is not installed.'}
    if not shutil.which('ffmpeg'):
        return {'available': False, 'engine': None, 'reason': 'ffmpeg is not installed (needed to convert audio).'}
    return {'available': True, 'engine': 'Vosk', 'reason': ''}


def transcribe(audio_path):
    """Return {'text', 'words': [{word,start,end,conf}], 'method'} or raise RuntimeError."""
    st = status()
    if not st['available']:
        raise RuntimeError(st['reason'])
    import vosk
    vosk.SetLogLevel(-1)
    with tempfile.TemporaryDirectory() as tmp:
        wav = os.path.join(tmp, 'in.wav')
        r = subprocess.run(['ffmpeg', '-y', '-i', audio_path, '-ar', '16000', '-ac', '1', '-f', 'wav', wav],
                           capture_output=True, timeout=120)
        if r.returncode != 0:
            raise RuntimeError('Audio could not be converted for recognition.')
        model = vosk.Model(os.environ['VOSK_MODEL_PATH'])
        wf = wave.open(wav, 'rb')
        rec = vosk.KaldiRecognizer(model, wf.getframerate())
        rec.SetWords(True)
        words, texts = [], []
        while True:
            data = wf.readframes(4000)
            if not data:
                break
            if rec.AcceptWaveform(data):
                res = json.loads(rec.Result())
                texts.append(res.get('text', ''))
                words += [{'word': w['word'], 'start': w['start'], 'end': w['end'], 'conf': w.get('conf')}
                          for w in res.get('result', [])]
        res = json.loads(rec.FinalResult())
        texts.append(res.get('text', ''))
        words += [{'word': w['word'], 'start': w['start'], 'end': w['end'], 'conf': w.get('conf')}
                  for w in res.get('result', [])]
    return {'text': ' '.join(t for t in texts if t).strip(), 'words': words, 'method': 'vosk'}
