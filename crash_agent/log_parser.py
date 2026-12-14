"""UE 크래시 로그 파서 (결정적 도구, LLM 없음).

지원 형식:
  1. UE 크래시 텍스트 로그 (.log)
     Unhandled Exception: EXCEPTION_ACCESS_VIOLATION reading address 0x0000000000000058
     Assertion failed: (Index >= 0) & (Index < ArrayNum) [File:...\\Array.h] [Line: 771]
     Ensure condition failed: ... / LowLevelFatalError [File:...] [Line: ...]
     [Callstack] 0x00007ffa1b2c3d4e UnrealEditor-CrashDemo.dll!AFoo::Bar() [D:\\Proj\\Source\\CrashDemo\\Foo.cpp:42]
  2. UE CrashReportClient XML (CrashContext.runtime-xml)
     <FGenericCrashContext><RuntimeProperties><ErrorMessage>...</ErrorMessage><CallStack>...</CallStack>...
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

_EXC = re.compile(r"Unhandled Exception:\s*(EXCEPTION_\w+)(?:\s+(?:reading|writing) address\s+(0x[0-9a-fA-F]+))?")
_ASSERT = re.compile(r"Assertion failed:\s*(.+?)\s*\[File:\s*(.+?)\]\s*\[Line:\s*(\d+)\]")
_ENSURE = re.compile(r"Ensure condition failed:\s*(.+?)\s*\[File:\s*(.+?)\]\s*\[Line:\s*(\d+)\]")
_LOW_LEVEL_FATAL = re.compile(r"LowLevelFatalError\s*\[File:\s*(.+?)\]\s*\[Line:\s*(\d+)\]\s*(.*)")
_FATAL = re.compile(r"Fatal error:?\s*(.*)")
_FRAME = re.compile(
    r"\[Callstack\]\s+(?:0x[0-9a-fA-F]+\s+)?(?P<module>[\w.\-]+)!(?P<func>.+?)"
    r"(?:\s+\[(?:(?P<file>[^\]]+?):(?P<line>\d+))?\])?\s*$"
)
_XML_FRAME = re.compile(
    r"^(?:\[Callstack\]\s+)?(?:0x[0-9a-fA-F]+\s+)?(?P<module>[\w.\-]+)!(?P<func>.+?)"
    r"(?:\s+\[(?:(?P<file>[^\]]+?):(?P<line>\d+))?\])?\s*$"
)
_XML_BARE_MODULE = re.compile(r"^(?P<module>[\w.\-]+)\s*$")
_ENGINE_MODULE = re.compile(r"^(UnrealEditor|UE4Editor|UnrealGame)[-_](Core|CoreUObject|Engine|Slate\w*|"
                            r"RenderCore|Renderer|RHI|D3D\w*|Launch|UnrealEd|\w*Physics\w*)\b")
_OS_MODULE = re.compile(r"^(kernel32|ntdll|KERNELBASE|ucrtbase|VCRUNTIME\d*)(\.dll)?$", re.I)

_WIN_USER_PATH = re.compile(r"(?i)([A-Za-z]:[\\/]+Users[\\/]+)[^\\/\s\"'\]\)]+")
_POSIX_USER_PATH = re.compile(r"(?i)(/(?:Users|home)/)[^/\s\"'\]\)]+")
_XML_FORBIDDEN = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.I)
_UNSYMBOLICATED_FUNC = re.compile(r"^(?:UnknownFunction|0x[0-9a-fA-F]+|\?+)$", re.I)


def mask_user_paths(text: str) -> str:
    """로그 원문이나 경로에서 사용자 계정 이름(C:\\Users\\<이름>, /Users/<이름>, /home/<이름>)을 마스킹한다."""
    if not text:
        return text
    token = "&lt;user&gt;" if text.lstrip().startswith("<") else "<user>"
    text = _WIN_USER_PATH.sub(rf"\g<1>{token}", text)
    return _POSIX_USER_PATH.sub(rf"\g<1>{token}", text)


def _norm_path(p: str | None) -> str | None:
    if not p:
        return None
    p = mask_user_paths(p).replace("\\", "/")
    eng_idx = p.find("/Engine/")
    if eng_idx >= 0:
        return p[eng_idx + 1:]
    plug_idx = p.find("/Plugins/")
    if plug_idx >= 0 and "/Source/" in p[plug_idx:]:
        return p[plug_idx + 1:]
    idx = p.find("/Source/")
    return p[idx + 1:] if idx >= 0 else p


def _is_engine(module: str, file: str | None) -> bool:
    if _OS_MODULE.match(module) or _ENGINE_MODULE.match(module):
        return True
    if file:
        norm = file.replace("\\", "/")
        if "/Engine/Source/" in norm or "/Engine/Plugins/" in norm or norm.startswith("Engine/"):
            return True
    return False


def _has_symbol(frame: dict[str, Any]) -> bool:
    if frame.get("file"):
        return True
    func = (frame.get("function") or "").strip()
    return bool(func) and not _UNSYMBOLICATED_FUNC.match(func)


def _is_unsymbolicated(frames: list[dict[str, Any]], assertion: dict[str, Any] | None) -> bool:
    """PDB 심볼이 전혀 풀리지 않아 코드 추적이 불가능한 Shipping 로그 여부를 판정한다."""
    if not frames:
        return False
    if assertion and assertion.get("file"):
        return False
    game_frames = [f for f in frames if not f["is_engine"]]
    if game_frames:
        return not any(_has_symbol(f) for f in game_frames)
    return not any(_has_symbol(f) for f in frames)


def _extract_exception(text: str) -> tuple[str, str | None, str, dict[str, Any] | None]:
    exception, address, message = "UNKNOWN", None, ""
    assertion = None

    if m := _EXC.search(text):
        exception, address = m.group(1), m.group(2)
        message = m.group(0)
    if m := _ASSERT.search(text):
        exception = "ASSERTION"
        assertion = {"expr": m.group(1), "file": _norm_path(m.group(2)), "line": int(m.group(3))}
        message = m.group(0)
    elif m := _ENSURE.search(text):
        if exception == "UNKNOWN":
            exception = "ASSERTION"
        assertion = {"expr": m.group(1), "file": _norm_path(m.group(2)), "line": int(m.group(3))}
        message = m.group(0)
    elif m := _LOW_LEVEL_FATAL.search(text):
        if exception == "UNKNOWN":
            exception = "FATAL_ERROR"
        assertion = {"expr": m.group(3).strip() or "LowLevelFatalError",
                     "file": _norm_path(m.group(1)), "line": int(m.group(2))}
        message = m.group(0).strip()
    if not message and (m := _FATAL.search(text)):
        message = m.group(0)
    return exception, address, message, assertion


def _xml_text(parent: ET.Element | None, tag: str) -> str:
    if parent is None:
        return ""
    el = parent.find(tag)
    return (el.text or "").strip() if el is not None else ""


def _parse_crash_context_xml(xml_text: str) -> dict[str, Any] | None:
    if _XML_FORBIDDEN.search(xml_text):
        return None
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return None

    rp = root.find("RuntimeProperties") if root.tag != "RuntimeProperties" else root
    if rp is None:
        rp = root

    error_msg = mask_user_paths(_xml_text(rp, "ErrorMessage"))
    is_assert = _xml_text(rp, "IsAssert").lower() == "true"
    is_ensure = _xml_text(rp, "IsEnsure").lower() == "true"

    exception, address, message, assertion = _extract_exception(error_msg)
    if exception == "UNKNOWN" and (is_assert or is_ensure):
        exception = "ASSERTION"
    if not message and error_msg:
        message = error_msg.splitlines()[0].strip()

    callstack_text = _xml_text(rp, "CallStack")
    thread_name = ""
    if not callstack_text:
        for th in rp.findall("./Threads/Thread"):
            if _xml_text(th, "IsCrashed").lower() == "true":
                callstack_text = _xml_text(th, "CallStack")
                thread_name = _xml_text(th, "ThreadName")
                if callstack_text:
                    break

    frames = []
    for raw_line in callstack_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if fm := _XML_FRAME.match(line):
            file = _norm_path(fm.group("file"))
            frames.append({
                "index": len(frames),
                "module": fm.group("module"),
                "function": fm.group("func").strip(),
                "file": file,
                "line": int(fm.group("line")) if fm.group("line") else 0,
                "is_engine": _is_engine(fm.group("module"), fm.group("file")),
            })
        elif bm := _XML_BARE_MODULE.match(line):
            mod = bm.group("module")
            frames.append({
                "index": len(frames),
                "module": mod,
                "function": "UnknownFunction",
                "file": None,
                "line": 0,
                "is_engine": _is_engine(mod, None),
            })

    context = {
        k: v for k, v in {
            "source": "CrashContext.runtime-xml",
            "game_name": _xml_text(rp, "GameName"),
            "engine_version": _xml_text(rp, "EngineVersion"),
            "platform": _xml_text(rp, "PlatformName"),
            "build_config": _xml_text(rp, "BuildConfiguration"),
            "crash_type": _xml_text(rp, "CrashType"),
            "thread_name": thread_name,
        }.items() if v
    }

    return {
        "exception": exception,
        "message": message,
        "address": address,
        "assertion": assertion,
        "frames": frames,
        "first_game_frame": next((f["index"] for f in frames if not f["is_engine"]), None),
        "unsymbolicated": _is_unsymbolicated(frames, assertion),
        "context": context,
    }


def parse_crash_log(log_text: str) -> dict[str, Any]:
    log_text = mask_user_paths(log_text)
    stripped = log_text.lstrip()
    if stripped.startswith("<") and ("<FGenericCrashContext" in log_text or "<RuntimeProperties" in log_text):
        parsed_xml = _parse_crash_context_xml(log_text)
        if parsed_xml is not None:
            return parsed_xml

    exception, address, message, assertion = _extract_exception(log_text)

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
        "unsymbolicated": _is_unsymbolicated(frames, assertion),
    }
