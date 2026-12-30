from __future__ import annotations

import os
import subprocess
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from google.cloud import texttospeech

from app.market import MarketSummary


def _render_chart(
    summary: MarketSummary,
    title: str,
    path: Path,
    aspect: str,
) -> None:
    if aspect == "short":
        size = (10.8, 19.2)
        chart_rect = (0.12, 0.30, 0.76, 0.43)
        title_y, stats_y, footer_y = 0.91, 0.81, 0.10
        title_size, body_size = 26, 19
    else:
        size = (19.2, 10.8)
        chart_rect = (0.13, 0.22, 0.74, 0.48)
        title_y, stats_y, footer_y = 0.91, 0.80, 0.08
        title_size, body_size = 31, 22

    figure = plt.figure(figsize=size, dpi=100, facecolor="#101827")
    axis = figure.add_axes(chart_rect)
    axis.set_facecolor("#172338")
    axis.plot(summary.dates, summary.closes, color="#60a5fa", linewidth=3, label="Close")
    axis.axhline(summary.sma, color="#fbbf24", linewidth=2, linestyle="--", label="Recent average")
    axis.tick_params(axis="x", colors="#d1d5db", labelrotation=35, labelsize=10)
    axis.tick_params(axis="y", colors="#d1d5db", labelsize=11)
    axis.grid(color="#475569", alpha=0.45)
    axis.legend(facecolor="#172338", labelcolor="white", loc="best")
    for spine in axis.spines.values():
        spine.set_color("#64748b")

    figure.text(0.5, title_y, title[:100], color="white", ha="center", va="center",
                fontsize=title_size, weight="bold", wrap=True)
    stats = (
        f"{summary.symbol}  |  {summary.direction.title()} "
        f"{summary.change_percent:+.2f}%  |  Recent average {summary.sma:.2f}"
    )
    figure.text(0.5, stats_y, stats, color="#cbd5e1", ha="center", va="center",
                fontsize=body_size, wrap=True)
    figure.text(
        0.5,
        footer_y,
        "Educational historical-data review only — not a forecast or financial advice",
        color="#fbbf24",
        ha="center",
        va="center",
        fontsize=max(12, body_size - 5),
        wrap=True,
    )
    figure.savefig(path, facecolor=figure.get_facecolor())
    plt.close(figure)


def render_videos(
    summary: MarketSummary,
    title: str,
    output_dir: Path,
) -> dict[str, Path]:
    client = texttospeech.TextToSpeechClient()
    response = client.synthesize_speech(
        input=texttospeech.SynthesisInput(text=summary.narration),
        voice=texttospeech.VoiceSelectionParams(
            language_code=os.getenv("TTS_LANGUAGE", "en-US"),
            name=os.getenv("TTS_VOICE", "en-US-Neural2-C"),
        ),
        audio_config=texttospeech.AudioConfig(
            audio_encoding=texttospeech.AudioEncoding.MP3,
            speaking_rate=1.0,
        ),
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    audio_path = output_dir / "narration.mp3"
    audio_path.write_bytes(response.audio_content)
    outputs: dict[str, Path] = {}
    for aspect, resolution in (("short", "1080:1920"), ("long", "1920:1080")):
        chart_path = output_dir / f"{aspect}.png"
        video_path = output_dir / f"{aspect}.mp4"
        _render_chart(summary, title, chart_path, aspect)
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-loop", "1", "-framerate", "30", "-i", str(chart_path),
                "-i", str(audio_path),
                "-vf", f"scale={resolution}:flags=lanczos,format=yuv420p",
                "-c:v", "libx264", "-tune", "stillimage", "-r", "30",
                "-c:a", "aac", "-b:a", "128k", "-shortest",
                "-movflags", "+faststart", str(video_path),
            ],
            check=True,
            timeout=900,
        )
        outputs[aspect] = video_path
    return outputs
