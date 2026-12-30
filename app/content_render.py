from __future__ import annotations

import re
import subprocess
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from google.cloud import texttospeech


TARGET_DURATIONS = {"long": 23 * 60, "short": 45}
MAX_TTS_CHARS = 600


def _split_text(text: str) -> list[str]:
    sentences = re.split(r"(?<=[.!?।])\s+", text.strip())
    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        while len(sentence) > MAX_TTS_CHARS:
            cut = sentence.rfind(" ", 0, MAX_TTS_CHARS)
            if cut < 1:
                cut = MAX_TTS_CHARS
            part, sentence = sentence[:cut].strip(), sentence[cut:].strip()
            if part:
                chunks.append(part)
        if current and len(current) + len(sentence) + 1 > MAX_TTS_CHARS:
            chunks.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        chunks.append(current)
    return chunks


def _run_ffmpeg(arguments: list[str]) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", *arguments],
        check=True,
        timeout=1800,
    )


def _probe_duration(path: Path) -> float:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return float(result.stdout.strip())


def _concat_file(output: Path, inputs: list[Path]) -> None:
    output.write_text(
        "".join(f"file '{path.as_posix()}'\n" for path in inputs),
        encoding="utf-8",
    )


def _synthesize_audio(
    narration: str,
    language: str,
    output: Path,
    client: texttospeech.TextToSpeechClient,
) -> None:
    locale = "hi-IN" if language == "hi" else "en-US"
    voice = "hi-IN-Neural2-A" if language == "hi" else "en-US-Neural2-C"
    chunks = _split_text(narration)
    if not chunks:
        raise ValueError("Generated narration is empty")
    chunk_paths: list[Path] = []
    for index, chunk in enumerate(chunks):
        response = client.synthesize_speech(
            input=texttospeech.SynthesisInput(text=chunk),
            voice=texttospeech.VoiceSelectionParams(
                language_code=locale,
                name=voice,
            ),
            audio_config=texttospeech.AudioConfig(
                audio_encoding=texttospeech.AudioEncoding.MP3,
                speaking_rate=1.0,
            ),
        )
        chunk_path = output.parent / f"{output.stem}-chunk-{index:04d}.mp3"
        chunk_path.write_bytes(response.audio_content)
        chunk_paths.append(chunk_path)
    concat_path = output.parent / f"{output.stem}-audio.txt"
    _concat_file(concat_path, chunk_paths)
    _run_ffmpeg(
        [
            "-f", "concat", "-safe", "0", "-i", str(concat_path),
            "-c:a", "libmp3lame", "-q:a", "3", str(output),
        ]
    )


def _render_slide(
    path: Path,
    topic: str,
    heading: str,
    chapter_number: int,
    chapter_count: int,
    language: str,
    vertical: bool,
) -> None:
    if language == "hi":
        from matplotlib import font_manager

        try:
            font_manager.findfont("Noto Sans Devanagari", fallback_to_default=False)
            plt.rcParams["font.family"] = "Noto Sans Devanagari"
        except ValueError:
            pass
    size = (10.8, 19.2) if vertical else (19.2, 10.8)
    figure = plt.figure(figsize=size, dpi=100, facecolor="#101827")
    for index in range(14):
        figure.add_artist(
            plt.Circle(
                (
                    (0.08 + index * 0.075) % 0.95,
                    0.1 + (index % 4) * 0.22,
                ),
                0.055 if vertical else 0.035,
                transform=figure.transFigure,
                color="#1e3a5f",
                alpha=0.45,
                zorder=0,
            )
        )
    label = "नया विषय • मूल व्याख्या" if language == "hi" else "TRENDING TOPIC • ORIGINAL EXPLAINER"
    figure.text(
        0.5, 0.84 if vertical else 0.78, label,
        color="#60a5fa", ha="center", va="center",
        fontsize=17 if vertical else 22, weight="bold", wrap=True,
    )
    figure.text(
        0.5, 0.64 if vertical else 0.54, heading[:100],
        color="white", ha="center", va="center",
        fontsize=32 if vertical else 42, weight="bold", wrap=True,
    )
    figure.text(
        0.5, 0.48 if vertical else 0.37, topic[:100],
        color="#cbd5e1", ha="center", va="center",
        fontsize=20 if vertical else 26, wrap=True,
    )
    figure.text(
        0.5, 0.18 if vertical else 0.16,
        f"{chapter_number:02d} / {chapter_count:02d}",
        color="#fbbf24", ha="center", va="center",
        fontsize=16 if vertical else 20,
    )
    figure.text(
        0.5, 0.08,
        "Original educational content • Verify important claims",
        color="#94a3b8", ha="center", va="center",
        fontsize=12 if vertical else 16,
    )
    figure.savefig(path, facecolor=figure.get_facecolor())
    plt.close(figure)


def _render_slideshow(
    slides: list[Path],
    audio_tracks: list[Path],
    durations: list[float],
    output: Path,
    target_duration: float,
    resolution: str,
) -> float:
    actual_duration = sum(durations)
    speed = actual_duration / target_duration
    if not 0.75 <= speed <= 1.25:
        raise ValueError(
            f"Generated narration duration is too far from {target_duration:g} seconds; "
            "refusing to create an unnaturally sped-up or slowed-down video"
        )
    scene_list = output.parent / f"{output.stem}-scenes.txt"
    audio_list = output.parent / f"{output.stem}-audio-list.txt"
    _concat_file(audio_list, audio_tracks)
    scene_text = "".join(
        f"file '{slide.as_posix()}'\nduration {duration:.4f}\n"
        for slide, duration in zip(slides, durations, strict=True)
    )
    scene_text += f"file '{slides[-1].as_posix()}'\n"
    scene_list.write_text(scene_text, encoding="utf-8")
    width, height = resolution.split(":")
    _run_ffmpeg(
        [
            "-f", "concat", "-safe", "0", "-i", str(scene_list),
            "-f", "concat", "-safe", "0", "-i", str(audio_list),
            "-vf",
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps=30,"
            f"setpts=PTS/{speed:.6f},format=yuv420p",
            "-af", f"atempo={speed:.6f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-b:a", "128k", "-t", f"{target_duration:.3f}",
            "-shortest", "-movflags", "+faststart", str(output),
        ]
    )
    final_duration = _probe_duration(output)
    if abs(final_duration - target_duration) > 2:
        raise RuntimeError(
            f"Rendered video is {final_duration:.1f}s; expected about "
            f"{target_duration:.0f}s"
        )
    return final_duration


def render_trending_videos(
    script: dict[str, Any],
    language: str,
    output_directory: Path,
) -> dict[str, Path]:
    output_directory.mkdir(parents=True, exist_ok=True)
    speech_client = texttospeech.TextToSpeechClient()
    chapters = script["long_chapters"]
    long_audio: list[Path] = []
    long_slides: list[Path] = []
    long_durations: list[float] = []

    for index, chapter in enumerate(chapters):
        audio_path = output_directory / f"long-chapter-{index:02d}.mp3"
        slide_path = output_directory / f"long-chapter-{index:02d}.png"
        _synthesize_audio(
            chapter["narration"],
            language,
            audio_path,
            speech_client,
        )
        _render_slide(
            slide_path,
            script["topic"],
            chapter["heading"],
            index + 1,
            len(chapters),
            language,
            vertical=False,
        )
        long_audio.append(audio_path)
        long_slides.append(slide_path)
        long_durations.append(_probe_duration(audio_path))

    short_audio_path = output_directory / "short-audio.mp3"
    short_slide_path = output_directory / "short.png"
    _synthesize_audio(
        script["short_narration"],
        language,
        short_audio_path,
        speech_client,
    )
    _render_slide(
        short_slide_path,
        script["topic"],
        script["short_title"],
        1,
        1,
        language,
        vertical=True,
    )
    short_duration = _probe_duration(short_audio_path)

    long_video = output_directory / "long-16x9.mp4"
    short_video = output_directory / "short-9x16.mp4"
    _render_slideshow(
        long_slides,
        long_audio,
        long_durations,
        long_video,
        TARGET_DURATIONS["long"],
        "1920:1080",
    )
    _render_slideshow(
        [short_slide_path],
        [short_audio_path],
        [short_duration],
        short_video,
        TARGET_DURATIONS["short"],
        "1080:1920",
    )
    return {"long": long_video, "short": short_video}
