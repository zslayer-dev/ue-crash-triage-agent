"""UE 크래시 로그 파서 (결정적 도구, LLM 없음).

지원 형식 (Windows 크래시 로그 기준):
  Unhandled Exception: EXCEPTION_ACCESS_VIOLATION reading address 0x0000000000000058
  Assertion failed: (Index >= 0) & (Index < ArrayNum) [File:...\\Array.h] [Line: 771]
  [Callstack] 0x00007ffa1b2c3d4e UnrealEditor-CrashDemo.dll!AFoo::Bar() [D:\\Proj\\Source\\CrashDemo\\Foo.cpp:42]
"""
from __future__ import annotations

import re
from typing import Any

_EXC = re.compile(r"Unhandled Exception:\s*(EXCEPTION_\w+)(?:\s+(?:reading|writing) address\s+(0x[0-9a-fA-F]+))?")
_ASSERT = re.compile(r"Assertion failed:\s*(.+?)\s*\[File:\s*(.+?)\]\s*\[Line:\s*(\d+)\]")
_ENSURE = re.compile(r"Ensure condition failed:\s*(.+?)\s*\[File:\s*(.+?)\]\s*\[Line:\s*(\d+)\]")
_LOW_LEVEL_FATAL = re.compile(r"LowLevelFatalError\s*\[File:\s*(.+?)\]\s*\[Line:\s*(\d+)\]\s*(.*)")
_FATAL = re.compile(r"Fatal error:?\s*(.*)")
_FRAME = re.compile(
    r"\[Callstack\]\s+(?:0x[0-9a-fA-F]+\s+)?(?P<module>[\w.\-]+)!(?P<func>.+?)"
    r"(?:\s+\[(?P<file>[^\]]+?):(?P<line>\d+)\])?\s*$"
)
_ENGINE_MODULE = re.compile(r"^(UnrealEditor|UE4Editor|UnrealGame)-(Core|CoreUObject|Engine|Slate\w*|"
                            r"RenderCore|Renderer|RHI|D3D\w*|Launch|UnrealEd|\w*Physics\w*)\b")
_OS_MODULE = re.compile(r"^(kernel32|ntdll|KERNELBASE|ucrtbase|VCRUNTIME\d*)\.dll$", re.I)

_WIN_USER_PATH = re.compile(r"(?i)([A-Za-z]:[\\/]+Users[\\/]+)[^\\/\s\"'\]\)]+")
_POSIX_USER_PATH = re.compile(r"(?i)(/(?:Users|home)/)[^/\s\"'\]\)]+")


def mask_user_paths(text: str) -> str:
    """로그 원문이나 경로에서 사용자 계정 이름(C:\\Users\\<이름>, /Users/<이름>, /home/<이름>)을 마스킹한다."""
    if not text:
        return text
    text = _WIN_USER_PATH.sub(r"\g<1><user>", text)
    return _POSIX_USER_PATH.sub(r"\g<1><user>", text)


def _norm_path(p: str | None) -> str | None:
    if not p:
        return None
    p = mask_user_paths(p).replace("\\", "/")
    idx = p.find("/Source/")
    return p[idx + 1:] if idx >= 0 else p


def _is_engine(module: str, file: str | None) -> bool:
    if _OS_MODULE.match(module) or _ENGINE_MODULE.match(module):
        return True
    if file and ("/Engine/Source/" in file.replace("\\", "/") or file.startswith("Engine/")):
        return True
    return False


def parse_crash_log(log_text: str) -> dict[str, Any]:
    log_text = mask_user_paths(log_text)
    exception, address, message = "UNKNOWN", None, ""
    assertion = None

    if m := _EXC.search(log_text):
        exception, address = m.group(1), m.group(2)
        message = m.group(0)
    if m := _ASSERT.search(log_text):
        exception = "ASSERTION"
        assertion = {"expr": m.group(1), "file": _norm_path(m.group(2)), "line": int(m.group(3))}
        message = m.group(0)
    elif m := _ENSURE.search(log_text):
        if exception == "UNKNOWN":
            exception = "ASSERTION"
        assertion = {"expr": m.group(1), "file": _norm_path(m.group(2)), "line": int(m.group(3))}
        message = m.group(0)
    elif m := _LOW_LEVEL_FATAL.search(log_text):
        if exception == "UNKNOWN":
            exception = "FATAL_ERROR"
        assertion = {"expr": m.group(3).strip() or "LowLevelFatalError",
                     "file": _norm_path(m.group(1)), "line": int(m.group(2))}
        message = m.group(0).strip()
    if not message and (m := _FATAL.search(log_text)):
        message = m.group(0)

    frames = []
    for line in log_text.splitlines():
        if fm := _FRAME.search(line.strip()):
            file = _norm_path(fm.group("file"))
            frames.append({
                "index": len(frames),
                "module": fm.group("module"),
                "function": fm.group("func").strip(),
                "file": file,
                "line": int(fm.group("line")) if fm.group("line") else 0,
                "is_engine": _is_engine(fm.group("module"), fm.group("file")),
            })

    return {
        "exception": exception,
        "message": message,
        "address": address,
        "assertion": assertion,
        "frames": frames,
        "first_game_frame": next((f["index"] for f in frames if not f["is_engine"]), None),
    }
