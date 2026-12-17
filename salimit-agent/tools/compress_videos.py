"""데모 녹화 파일을 720p·30fps로 줄여 인지감성\\videos 폴더에 저장 (원본은 그대로 둠).

준비(한 번만): python -m pip install imageio-ffmpeg
실행:         python tools/compress_videos.py          (720p → 인지감성\\videos)
             python tools/compress_videos.py --hd     (원본 해상도 1920 → 인지감성\\videos_hd, 글자가 더 선명)
"""
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg

SRC = Path.home() / "Videos" / "Captures"
HD = "--hd" in sys.argv
OUT = Path(__file__).resolve().parents[2] / ("videos_hd" if HD else "videos")
KEYWORD = "Visual Studio Code 2026-12-1"               # VS Code 창을 녹화한 데모 파일만


def main():
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    OUT.mkdir(exist_ok=True)
    files = sorted(p for p in SRC.glob("*.mp4") if KEYWORD in p.name)
    if not files:
        sys.exit(f"{SRC} 에 VS Code 녹화 파일이 없음")
    for src in files:
        dst = OUT / src.name.replace("● ", "")
        if dst.exists():
            print(f"건너뜀(이미 있음): {dst.name}")
            continue
        print(f"압축 중: {src.name} ({src.stat().st_size / 1e6:.0f}MB)")
        subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(src),
                        "-vf", ("fps=30" if HD else "scale=1280:-2,fps=30"), "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", "24" if HD else "28",
                        "-c:a", "aac", "-b:a", "96k", str(dst)], check=True)
        print(f"  → {dst.name} ({dst.stat().st_size / 1e6:.0f}MB)")
    print(f"완료: {OUT}")


if __name__ == "__main__":
    main()
