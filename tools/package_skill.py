"""dist/kosensus.zip 을 만든다(Claude 설정 > Skills 에 올리는 파일). 폴더 이름 = 스킬 이름."""
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "kosensus"
OUT = ROOT / "dist" / "kosensus.zip"


def main():
    OUT.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(SKILL.rglob("*")):
            if p.is_dir() or "__pycache__" in p.parts or p.suffix == ".pyc":
                continue
            z.write(p, Path("kosensus") / p.relative_to(SKILL))
    print(f"{OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
