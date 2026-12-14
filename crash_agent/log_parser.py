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
_FATAL = re.compile(r"Fatal error:?\s*(.*)")
_FRAME = re.compile(
    r"\[Callstack\]\s+(0x[0-9a-fA-F]+)\s+(?P<module>[\w.\-]+)!(?P<func>.+?)"
    r"(?:\s+\[(?P<file>[^\]]+?):(?P<line>\d+)\])?\s*$"
)
_ENGINE_MODULE = re.compile(r"^(UnrealEditor|UE4Editor|UnrealGame)-(Core|CoreUObject|Engine|Slate\w*|"
                            r"RenderCore|Renderer|RHI|D3D\w*|Launch|UnrealEd|\w*Physics\w*)\b")
_OS_MODULE = re.compile(r"^(kernel32|ntdll|KERNELBASE|ucrtbase|VCRUNTIME\d*)\.dll$", re.I)


def _norm_path(p: str | None) -> str | None:
    if not p:
        return None
    p = p.replace("\\", "/")
    # 사용자 경로 마스킹 (PRD 10)
    p = re.sub(r"(?i)/Users/[^/]+/", "/Users/<user>/", p)
    idx = p.find("/Source/")
    return p[idx + 1:] if idx >= 0 else p


def _is_engine(module: str, file: str | None) -> bool:
    if _OS_MODULE.match(module) or _ENGINE_MODULE.match(module):
        return True
    if file and ("/Engine/Source/" in file.replace("\\", "/") or file.startswith("Engine/")):
        return True
    return False


def parse_crash_log(log_text: str) -> dict[str, Any]:
    exception, address, message = "UNKNOWN", None, ""
    assertion = None

    if m := _EXC.search(log_text):
        exception, address = m.group(1), m.group(2)
        message = m.group(0)
    if m := _ASSERT.search(log_text):
        exception = "ASSERTION"
        assertion = {"expr": m.group(1), "file": _norm_path(m.group(2)), "line": int(m.group(3))}
        message = m.group(0)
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
