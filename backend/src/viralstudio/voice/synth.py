"""Local Indic Parler-TTS synthesis.

The model is loaded once per worker job and run on CUDA. There is no cloud
or paid fallback: missing access/dependencies and missing CUDA are reported
as errors. VIRALSTUDIO_VOICE_FAKE=1 is an explicit test-only tone generator.
"""
from __future__ import annotations

import os
import re
import shutil
import uuid
from pathlib import Path

from .audio import concatenate_wavs, write_tone_wav

MODEL_ID = 'ai4bharat/indic-parler-tts'
# Parler-TTS can occasionally fail to emit EOS and decode all 2610 max tokens
# (~30 s of audio per chunk). Capping decode keeps generation bounded and fast.
MAX_NEW_TOKENS = 700
# Chunk length used to be 240 chars; shorter chunks are more stable for the
# multilingual model and keep each decode well inside MAX_NEW_TOKENS.
CHUNK_MAX_CHARS = 170


def split_chunks(text: str, max_chars: int = CHUNK_MAX_CHARS) -> list[str]:
    """Split long narration at sentence boundaries for stable TTS chunks."""
    cleaned = re.sub(r'\s+', ' ', str(text or '')).strip()
    if not cleaned:
        return []
    sentences = [s.strip() for s in re.findall(r'[^।.!?]+[।.!?]*', cleaned) if s.strip()]
    chunks: list[str] = []
    current = ''
    for sentence in sentences or [cleaned]:
        pieces = [sentence]
        if len(sentence) > max_chars:
            pieces = []
            piece = ''
            for word in sentence.split():
                if len(word) > max_chars:
                    if piece:
                        pieces.append(piece)
                    slices = [word[i:i + max_chars] for i in range(0, len(word), max_chars)]
                    pieces.extend(slices[:-1])
                    piece = slices[-1]
                elif piece and len(piece) + 1 + len(word) > max_chars:
                    pieces.append(piece)
                    piece = word
                else:
                    piece = f'{piece} {word}'.strip()
            if piece:
                pieces.append(piece)
        for piece in pieces:
            if current and len(current) + 1 + len(piece) > max_chars:
                chunks.append(current)
                current = piece
            else:
                current = f'{current} {piece}'.strip()
    if current:
        chunks.append(current)
    return chunks


class FakeSynthesizer:
    """Explicit test double; never selected unless the env flag is set."""

    device = 'test'
    device_name = 'Test tone generator'

    def generate(self, text: str, voice_description: str, output: Path) -> None:
        write_tone_wav(output, text)


class ParlerSynthesizer:
    def __init__(self, prefer_cpu: bool = False):
        os.environ.setdefault('USE_TF', '0')
        os.environ.setdefault('TRANSFORMERS_NO_TF', '1')
        os.environ.setdefault('TF_CPP_MIN_LOG_LEVEL', '3')
        # The voice venv inherits a user-level TensorFlow whose protobuf
        # stubs conflict with this venv. Shadow it so optional imports
        # (tensorboard via audiotools) fall back instead of failing.
        import sys

        sys.modules.setdefault('tensorflow', None)
        try:
            import soundfile as sf
            import torch
            from transformers import AutoTokenizer
            try:
                from parler_tts import ParlerTTSForConditionalGeneration
            except ImportError:
                from transformers import ParlerTTSForConditionalGeneration
        except Exception as exc:
            raise RuntimeError(
                'Voice dependencies are not ready in backend/.venv-voice. '
                f'Install parler-tts, descript-audio-codec, soundfile and sentencepiece there. ({exc})'
            ) from exc

        self.sf = sf
        self.torch = torch
        if prefer_cpu or os.environ.get('VIRALSTUDIO_VOICE_ALLOW_CPU') == '1':
            self.device = 'cpu'
        elif torch.cuda.is_available():
            self.device = 'cuda:0'
        else:
            raise RuntimeError(
                'CUDA is not available to the voice worker, so generation was not started. '
                'Check that the RTX GPU and CUDA PyTorch are visible in backend/.venv-voice, '
                'or use Retry on CPU.'
            )
        self.device_name = (
            torch.cuda.get_device_name(0) if self.device.startswith('cuda') else 'CPU'
        )
        dtype = torch.float16 if self.device.startswith('cuda') else torch.float32
        try:
            self.model = ParlerTTSForConditionalGeneration.from_pretrained(
                MODEL_ID, torch_dtype=dtype,
            ).to(self.device)
            self.model.eval()
            self.prompt_tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)
            text_encoder = getattr(self.model.config, 'text_encoder', None)
            if isinstance(text_encoder, dict):
                description_model = (
                    text_encoder.get('_name_or_path')
                    or text_encoder.get('name_or_path')
                    or MODEL_ID
                )
            else:
                description_model = (
                    getattr(text_encoder, '_name_or_path', None)
                    or getattr(text_encoder, 'name_or_path', None)
                    or MODEL_ID
                )
            self.description_tokenizer = AutoTokenizer.from_pretrained(description_model)
        except Exception as exc:
            message = str(exc)
            lowered = message.lower()
            if any(word in lowered for word in ('gated', '401', 'restricted', 'unauthorized')):
                raise RuntimeError(
                    'Indic Parler-TTS access is gated. Accept the model terms at '
                    'https://huggingface.co/ai4bharat/indic-parler-tts, then run '
                    'backend/.venv-voice/Scripts/python.exe -m huggingface_hub.commands.huggingface_cli login and retry. '
                    'No paid or cloud fallback was used.'
                ) from exc
            raise RuntimeError(f'Could not load Indic Parler-TTS locally: {message}') from exc
        self.sample_rate = int(getattr(self.model.config, 'sampling_rate', 44100))

    def _generate_chunk(self, text: str, voice_description: str, output: Path) -> None:
        description = self.description_tokenizer(
            voice_description, return_tensors='pt',
        ).to(self.device)
        prompt = self.prompt_tokenizer(text, return_tensors='pt').to(self.device)
        with self.torch.inference_mode():
            generation = self.model.generate(
                input_ids=description.input_ids,
                attention_mask=description.attention_mask,
                prompt_input_ids=prompt.input_ids,
                prompt_attention_mask=prompt.attention_mask,
                max_new_tokens=MAX_NEW_TOKENS,
            )
        audio = generation.detach().cpu().float().numpy().squeeze()
        if getattr(audio, 'ndim', 1) > 1:
            audio = audio.mean(axis=0)
        if audio.size == 0:
            raise RuntimeError('The TTS model returned empty audio')
        self.sf.write(str(output), audio, self.sample_rate, subtype='PCM_16')

    def generate(self, text: str, voice_description: str, output: Path) -> None:
        chunks = split_chunks(text)
        if not chunks:
            raise ValueError('Spoken text is empty')
        output.parent.mkdir(parents=True, exist_ok=True)
        tmp_dir = output.parent / f'.voice-tmp-{uuid.uuid4().hex[:12]}'
        tmp_dir.mkdir(parents=True, exist_ok=False)
        try:
            chunk_paths = []
            for index, chunk in enumerate(chunks, start=1):
                chunk_path = tmp_dir / f'chunk-{index:03d}.wav'
                # Retry transient Parler-TTS decode glitches (e.g. "tuple index
                # out of range") with a different random seed before failing.
                last_error = None
                for attempt in range(3):
                    try:
                        self._generate_chunk(chunk, voice_description, chunk_path)
                        last_error = None
                        break
                    except Exception as exc:
                        last_error = exc
                        chunk_path.unlink(missing_ok=True)
                if last_error is not None:
                    raise last_error
                chunk_paths.append(chunk_path)
            if len(chunk_paths) == 1:
                os.replace(chunk_paths[0], output)
            else:
                concatenate_wavs(chunk_paths, output, gap_seconds=0.12)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def load_synthesizer(prefer_cpu: bool = False):
    if os.environ.get('VIRALSTUDIO_VOICE_FAKE') == '1':
        return FakeSynthesizer()
    return ParlerSynthesizer(prefer_cpu=prefer_cpu)
