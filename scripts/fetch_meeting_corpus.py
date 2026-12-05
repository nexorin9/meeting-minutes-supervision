"""公开中文会议语料取数（AliMeeting / OpenSLR 119，仅公开样例）。

脚本化、可重跑、断网降级：下载失败不抛失败，改为在 ``tests/stress/`` 生成合成
会议脚本，并在 ``tests/corpus/MANIFEST.md`` 标 ``degraded=true``。合成数据禁止
参与金标准通过判定（金标准只读 ``tests/gold/``）。

**仅公开样例**：落地页链接优先 sample/demo/dev/eval/test，且单文件体积上限
64 MB；完整训练集（数 GB）一律跳过并走降级，避免误把全量数据当样例下载。

完整性门槛：≥20 场会议 / ≥2000 句人工转写 / 累计音频 ≥20 秒；缺项逐条报出，
已落盘的非空文件跳过重下（重跑续传）。超时 5 秒，无外网环境下不会挂住测试。

显式错误码：``E_CORPUS_FETCH_UNAVAILABLE`` / ``E_CORPUS_INCOMPLETE``。
退出码：正常完成与降级均为 0；真实语料已落盘但校验缺项为 2。

用法：``python scripts/fetch_meeting_corpus.py``。
"""

from __future__ import annotations

import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import wave
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORPUS_DIR = PROJECT_ROOT / "tests" / "corpus"
STRESS_DIR = PROJECT_ROOT / "tests" / "stress"
MANIFEST_NAME = "MANIFEST.md"

SOURCE_NAME = "AliMeeting（中文会议语音数据集）"
SOURCE_URL = "https://www.openslr.org/119/"
LICENSE = "CC BY-SA 4.0"
FETCH_TIMEOUT_SEC = 5.0
MAX_DOWNLOADS = 1
MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024

MIN_MEETINGS = 20
MIN_UTTERANCES = 2000
MIN_AUDIO_SECONDS = 20.0
MEETINGS_DIRNAME = "meetings"

SYNTH_MEETINGS = 20
SYNTH_LINES_PER_MEETING = 100

EXIT_OK = 0
EXIT_DEGRADED_OK = 0
EXIT_VERIFY_FAILED = 2

ERR_FETCH_UNAVAILABLE = "E_CORPUS_FETCH_UNAVAILABLE"
ERR_VERIFY_INCOMPLETE = "E_CORPUS_INCOMPLETE"

_SYNTH_TEMPLATES = (
    "各位领导早上好，今天先过一下上周的值班和交接班情况。",
    "设备科这边把巡检记录补一下，下周五之前给我。",
    "这个病例的趋势还要再看，先请相关科室一起讨论。",
    "会诊意见记到病程里，别只写在会诊单上。",
    "抢救记录六小时内补完，时间写到分钟。",
    "术前讨论的结论入病历，术者本人必须参加。",
    "值班表贴出来，周末的班也要排进去。",
    "危急值接到以后复读确认，马上通知主管医师。",
    "病历修改留痕的日志导出来给质控科。",
    "散会以后各科室按分工落实，有问题随时沟通。",
)


class FetchUnavailable(ValueError):
    """取数通道不可用（显式错误码 ``E_CORPUS_FETCH_UNAVAILABLE``）。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.code = ERR_FETCH_UNAVAILABLE


@dataclass(frozen=True)
class VerifyResult:
    """完整性校验结果：计数与逐条缺项。"""

    ok: bool
    meeting_count: int
    utterance_count: int
    audio_seconds: float
    missing: tuple[str, ...]


def _open_url(url: str, timeout: float = FETCH_TIMEOUT_SEC):
    """打开公开 URL；短超时，避免无外网时长时间挂起。"""
    request = urllib.request.Request(
        url, headers={"User-Agent": "mms-corpus-fetch/1.0"}
    )
    return urllib.request.urlopen(request, timeout=timeout)


def _http_get(url: str, timeout: float = FETCH_TIMEOUT_SEC) -> bytes:
    """读取公开页面字节；测试用 monkeypatch 模拟离线，不真下载。"""
    with _open_url(url, timeout) as response:
        return response.read()


def discover_download_urls(html: str, base_url: str = SOURCE_URL) -> list[str]:
    """从 OpenSLR 落地页解析公开压缩包链接（只取 zip / tar.gz / tgz）。"""
    urls: list[str] = []
    for href in re.findall(r"href=[\"']([^\"']+)[\"']", html, flags=re.I):
        if not re.search(r"\.(zip|tar\.gz|tgz)(\?.*)?$", href, flags=re.I):
            continue
        full = urllib.parse.urljoin(base_url, href)
        if full not in urls:
            urls.append(full)
    return urls


def _is_sample_url(url: str) -> bool:
    """按文件名判断是否为公开样例而非完整训练集。"""
    name = Path(urllib.parse.urlparse(url).path).name.lower()
    return any(key in name for key in ("sample", "demo", "dev", "eval", "test"))


def fetch_source_index() -> list[str]:
    """读落地页并列出公开样例下载地址；无链接视为取数不可用。"""
    html = _http_get(SOURCE_URL).decode("utf-8", errors="replace")
    urls = discover_download_urls(html)
    if not urls:
        raise FetchUnavailable("落地页未发现公开压缩包链接")
    urls.sort(key=lambda url: 0 if _is_sample_url(url) else 1)
    return urls


def download_file(url: str, dest: Path) -> Path:
    """下载单个公开样例；已存在非空文件跳过，超过体积上限即降级，不下载全量数据。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    partial = dest.with_name(dest.name + ".part")
    try:
        with _open_url(url) as response:
            declared = response.headers.get("Content-Length")
            if declared:
                try:
                    if int(declared) > MAX_DOWNLOAD_BYTES:
                        raise FetchUnavailable(
                            f"非公开样例体积（{declared} 字节）超过上限，跳过：{url}"
                        )
                except ValueError:
                    pass
            written = 0
            with partial.open("wb") as handle:
                for chunk in iter(lambda: response.read(65536), b""):
                    written += len(chunk)
                    if written > MAX_DOWNLOAD_BYTES:
                        raise FetchUnavailable("下载超过样例体积上限，跳过")
                    handle.write(chunk)
    except Exception:
        partial.unlink(missing_ok=True)
        raise
    partial.replace(dest)
    return dest


def wav_duration_seconds(path: Path) -> float:
    """WAV 时长（秒）；非 WAV 或损坏文件记 0，不抛错。"""
    try:
        with wave.open(str(path), "rb") as handle:
            rate = handle.getframerate()
            return handle.getnframes() / rate if rate else 0.0
    except (OSError, EOFError, wave.Error):
        return 0.0


def verify_corpus(root: Path) -> VerifyResult:
    """校验落盘语料规模：文件数、转写行数、音频时长，缺项逐条返回。"""
    meetings_root = root / MEETINGS_DIRNAME
    meeting_count = 0
    utterance_count = 0
    audio_seconds = 0.0
    if meetings_root.is_dir():
        for meeting_dir in sorted(path for path in meetings_root.iterdir() if path.is_dir()):
            transcripts = sorted(meeting_dir.glob("*.txt"))
            audio_files = sorted(
                [*meeting_dir.glob("*.wav"), *meeting_dir.glob("*.flac")]
            )
            if not (transcripts and audio_files):
                continue
            meeting_count += 1
            for transcript in transcripts:
                lines = transcript.read_text(
                    encoding="utf-8", errors="replace"
                ).splitlines()
                utterance_count += sum(1 for line in lines if line.strip())
            for audio in audio_files:
                audio_seconds += wav_duration_seconds(audio)

    missing: list[str] = []
    if meeting_count < MIN_MEETINGS:
        missing.append(f"会议数 {meeting_count} < {MIN_MEETINGS}")
    if utterance_count < MIN_UTTERANCES:
        missing.append(f"人工转写行数 {utterance_count} < {MIN_UTTERANCES}")
    if audio_seconds < MIN_AUDIO_SECONDS:
        missing.append(f"音频累计时长 {audio_seconds:.1f}s < {MIN_AUDIO_SECONDS:.1f}s")
    return VerifyResult(
        ok=not missing,
        meeting_count=meeting_count,
        utterance_count=utterance_count,
        audio_seconds=audio_seconds,
        missing=tuple(missing),
    )


def synthesize_stress_corpus(
    stress_dir: Path,
    meetings: int | None = None,
    lines_per_meeting: int | None = None,
) -> list[Path]:
    """断网降级：生成合成会议脚本，只落 ``tests/stress/``，不进金标准。"""
    count = SYNTH_MEETINGS if meetings is None else meetings
    line_count = SYNTH_LINES_PER_MEETING if lines_per_meeting is None else lines_per_meeting
    root = stress_dir / "synthetic"
    root.mkdir(parents=True, exist_ok=True)
    (root / "README.txt").write_text(
        "本目录为取数脚本断网降级生成的合成会议脚本，只用于压力与流程回归；"
        "禁止参与 tests/gold/ 金标准通过判定。\n",
        encoding="utf-8",
    )
    written: list[Path] = []
    for index in range(1, count + 1):
        path = root / f"MEET-{index:02d}.txt"
        lines = [f"# 合成会议脚本 MEET-{index:02d}（不参与金标准判定）"]
        for line_no in range(line_count):
            speaker = f"SPK{line_no % 3 + 1}"
            lines.append(f"{speaker} {_SYNTH_TEMPLATES[line_no % len(_SYNTH_TEMPLATES)]}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        written.append(path)
    return written


def write_manifest(
    root: Path,
    *,
    degraded: bool,
    reason: str,
    result: VerifyResult,
    downloaded: tuple[str, ...],
    fetched_at: str | None = None,
) -> Path:
    """写 tests/corpus/MANIFEST.md：来源、许可、下载时间、降级标记与缺项。"""
    root.mkdir(parents=True, exist_ok=True)
    stamp = fetched_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines = [
        "# 公开会议语料取数清单",
        "",
        f"- 来源：{SOURCE_NAME}",
        f"- 来源 URL：{SOURCE_URL}",
        f"- 许可：{LICENSE}（署名与同方式共享义务见 tests/gold/ATTRIBUTION.txt）",
        f"- 下载时间：{stamp}",
        f"- degraded={'true' if degraded else 'false'}",
        f"- 降级原因：{reason or '无'}",
        f"- 会议数：{result.meeting_count}（门槛 ≥{MIN_MEETINGS}）",
        f"- 人工转写行数：{result.utterance_count}（门槛 ≥{MIN_UTTERANCES}）",
        f"- 音频累计时长：{result.audio_seconds:.1f}s（门槛 ≥{MIN_AUDIO_SECONDS:.1f}s）",
        f"- 缺项清单：{'；'.join(result.missing) if result.missing else '无'}",
        f"- 已下载文件：{'、'.join(downloaded) if downloaded else '无'}",
        "",
    ]
    if degraded:
        lines += [
            "## 降级声明",
            "",
            "取数失败时脚本在 `tests/stress/synthetic/` 生成合成会议脚本，"
            "只用于压力与流程回归；**合成数据禁止参与金标准通过判定**"
            "（金标准只读取 `tests/gold/`）。`degraded=true` 表示未取回真实公开语料。",
            "",
        ]
    else:
        lines += [
            "## 校验结论",
            "",
            f"真实公开语料已落盘，完整性校验{'通过' if result.ok else '未通过'}。",
            "",
        ]
    path = root / MANIFEST_NAME
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def main(corpus_dir: Path | None = None, stress_dir: Path | None = None) -> int:
    """入口：联网取数成功走校验，失败走降级且退出码 0。"""
    root = corpus_dir if corpus_dir is not None else CORPUS_DIR
    stress = stress_dir if stress_dir is not None else STRESS_DIR
    root.mkdir(parents=True, exist_ok=True)
    try:
        urls = fetch_source_index()
        raw_dir = root / "raw"
        downloaded: list[str] = []
        for url in urls[:MAX_DOWNLOADS]:
            name = Path(urllib.parse.urlparse(url).path).name or "sample.zip"
            downloaded.append(str(download_file(url, raw_dir / name)))
        result = verify_corpus(root)
        write_manifest(
            root, degraded=False, reason="", result=result, downloaded=tuple(downloaded)
        )
        if not result.ok:
            print(
                f"完整性校验未通过（{ERR_VERIFY_INCOMPLETE}）：" + "；".join(result.missing),
                file=sys.stderr,
            )
            return EXIT_VERIFY_FAILED
        print(
            f"语料已落盘：{root}；{result.meeting_count} 场 / "
            f"{result.utterance_count} 句 / {result.audio_seconds:.1f}s"
        )
        return EXIT_OK
    except (FetchUnavailable, urllib.error.URLError, OSError, TimeoutError) as exc:
        reason = f"{type(exc).__name__}: {exc}"
        synthesize_stress_corpus(stress)
        result = verify_corpus(root)
        write_manifest(
            root, degraded=True, reason=reason, result=result, downloaded=()
        )
        print(f"取数失败已降级（degraded=true）：{reason}", file=sys.stderr)
        return EXIT_DEGRADED_OK


if __name__ == "__main__":
    sys.exit(main())
