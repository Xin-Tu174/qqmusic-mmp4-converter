"""QQ 音乐 musicex 加密码音频（.mmp4 / .mgg / .mflac）解密与 MP3 转换内核。

对外接口：
    check_environment()            环境自检
    collect_files(paths)           展开文件/目录
    Converter(...).convert_one()   单文件转换（线程安全，可并发调用）
    read_tags_for(src_path)        从 .lrc / 文件名推断标签

性能要点：
  * 数据层解密优先调用 bin/qqdec.exe（原生实现，比纯 Python 快 ~25x）
  * 纯 Python 实现保留为回退路径（qqdec.exe 缺失时）
  * 只按需读取文件头尾，不把整个加密文件读进内存
"""
import ctypes
import ctypes.wintypes as wt
import os
import re
import shutil
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))


def resource_dir():
    """打包进 exe 的只读资源目录。"""
    return getattr(sys, "_MEIPASS", HERE)


def app_dir():
    """程序目录（exe 所在目录 / 脚本目录）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return HERE


def data_dir():
    """可写数据目录：优先程序目录，不可写则退回 %LOCALAPPDATA%。"""
    candidates = [app_dir()]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(os.path.join(local, "QQMusicMP3"))
    for candidate in candidates:
        try:
            os.makedirs(candidate, exist_ok=True)
            probe = os.path.join(candidate, ".writable")
            with open(probe, "w") as fh:
                fh.write("1")
            os.remove(probe)
            return candidate
        except OSError:
            continue
    return app_dir()


VENDOR = os.path.join(resource_dir(), "vendor")
if VENDOR not in sys.path:
    sys.path.insert(0, VENDOR)

from qmunlock import qmc2                # noqa: E402
from qmunlock import ekey as qekey       # noqa: E402

SOURCE_EXTS = (".mmp4", ".mgg", ".mflac")
MUSICEX_MAGIC = b"musicex\x00"

# ------------------------------------------------------------------ win32
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01
TH32CS_SNAPPROCESS = 0x2

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_psapi = ctypes.WinDLL("psapi", use_last_error=True)


class _MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_ulonglong), ("AllocationBase", ctypes.c_ulonglong),
                ("AllocationProtect", wt.DWORD), ("__a1", wt.DWORD),
                ("RegionSize", ctypes.c_ulonglong), ("State", wt.DWORD),
                ("Protect", wt.DWORD), ("Type", wt.DWORD), ("__a2", wt.DWORD)]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)), ("th32ModuleID", wt.DWORD),
                ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


_k32.OpenProcess.restype = wt.HANDLE
_k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_k32.ReadProcessMemory.restype = wt.BOOL
_k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
_k32.VirtualQueryEx.restype = ctypes.c_size_t
_k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(_MBI),
                                ctypes.c_size_t]
_k32.CloseHandle.argtypes = [wt.HANDLE]
_k32.QueryFullProcessImageNameW.restype = wt.BOOL
_k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR,
                                            ctypes.POINTER(wt.DWORD)]
_k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
_k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
_k32.Process32FirstW.restype = wt.BOOL
_k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_k32.Process32NextW.restype = wt.BOOL
_k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_psapi.EnumProcesses.restype = wt.BOOL
_psapi.EnumProcesses.argtypes = [ctypes.POINTER(wt.DWORD), wt.DWORD, ctypes.POINTER(wt.DWORD)]

_AUTHST_PATTERNS = [
    re.compile(rb'"authst"\s*:\s*"([0-9A-Za-z_\-=]{20,})"'),
    re.compile(rb'authst=([0-9A-Za-z_\-=]{20,})'),
    re.compile(rb'\\"authst\\"\s*:\s*\\"([0-9A-Za-z_\-=]{20,})'),
]
_U16_NEEDLE = b"a\x00u\x00t\x00h\x00s\x00t\x00"
_U16_PATTERN = re.compile(r'"authst"\s*:\s*"([0-9A-Za-z_\-=]{20,})"')

QQMUSIC_EXES = {"qqmusic.exe", "qqmusicdesktop.exe", "qqmusicservice.exe",
                "qqmusiccloud.exe", "qqmusichelper.exe"}


class AppError(Exception):
    """可直接展示给用户的错误。"""


class Result(object):
    def __init__(self, path, ok, out_path=None, message="", fmt="", tags=None):
        self.path = path
        self.ok = ok
        self.out_path = out_path
        self.message = message
        self.fmt = fmt
        self.tags = tags or {}

    def __repr__(self):
        return "<Result ok=%s %s>" % (self.ok, self.path)


# ------------------------------------------------------------------ 进程 / 凭据
def is_qqmusic_process(name):
    low = os.path.basename(name).lower()
    if low in QQMUSIC_EXES:
        return True
    return low.startswith("qqmusic") and low.endswith(".exe") and "mp3" not in low


def _exe_name(pid):
    handle = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        length = wt.DWORD(1024)
        if _k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(length)):
            return os.path.basename(buf.value)
        return ""
    finally:
        _k32.CloseHandle(handle)


def _enum_pids():
    size = 4096
    for _ in range(6):
        arr = (wt.DWORD * size)()
        needed = wt.DWORD(0)
        if not _psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(needed)):
            return []
        count = needed.value // ctypes.sizeof(wt.DWORD)
        if count < size:
            return [arr[i] for i in range(count) if arr[i]]
        size *= 2
    return []


def _toolhelp_pids():
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == wt.HANDLE(-1).value:
        return []
    found = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = _k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if is_qqmusic_process(entry.szExeFile):
                found.append((int(entry.th32ProcessID), entry.szExeFile))
            ok = _k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _k32.CloseHandle(snap)
    return found


def _sweep_pids(max_pid=65536):
    found = []
    for pid in range(4, max_pid, 4):
        name = _exe_name(pid)
        if name and is_qqmusic_process(name):
            found.append((int(pid), name))
    return found


def qqmusic_pids():
    for pid in _enum_pids():
        name = _exe_name(pid)
        if name and is_qqmusic_process(name):
            return [(int(pid), name)]
    found = _toolhelp_pids()
    if found:
        return found
    return _sweep_pids()


def _extract_authst(blob):
    for pat in _AUTHST_PATTERNS:
        m = pat.search(blob)
        if m:
            return m.group(1).decode("ascii", "ignore")
    if _U16_NEEDLE in blob:
        text = blob.decode("utf-16-le", "ignore")
        m = _U16_PATTERN.search(text)
        if m:
            return m.group(1)
    return None


def _scan_authst(pid):
    handle = _k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not handle:
        raise AppError("无法读取 QQ 音乐进程内存（错误码 %d）。\n"
                       "若 QQ 音乐以管理员身份运行，请同样以管理员身份运行本程序。"
                       % ctypes.get_last_error())
    try:
        addr = 0
        carry = b""
        chunk = 8 * 1024 * 1024
        while addr < 0x7FFFFFFF0000:
            mbi = _MBI()
            if not _k32.VirtualQueryEx(handle, ctypes.c_void_p(addr), ctypes.byref(mbi),
                                       ctypes.sizeof(mbi)):
                break
            base, size = mbi.BaseAddress, mbi.RegionSize
            nxt = base + size if size else base + 0x1000
            if (mbi.State == MEM_COMMIT and size and mbi.Protect != PAGE_NOACCESS
                    and not (mbi.Protect & PAGE_GUARD)):
                off = 0
                while off < size:
                    cnt = min(size - off, chunk)
                    buf = ctypes.create_string_buffer(cnt)
                    read = ctypes.c_size_t(0)
                    if _k32.ReadProcessMemory(handle, ctypes.c_void_p(base + off), buf, cnt,
                                              ctypes.byref(read)) and read.value:
                        blob = carry + buf.raw[:read.value]
                        token = _extract_authst(blob)
                        if token:
                            return token
                        carry = blob[-64:]
                    off += cnt
            if nxt <= addr:
                break
            addr = nxt
        return None
    finally:
        _k32.CloseHandle(handle)


def read_uin():
    ini = os.path.join(os.environ.get("APPDATA", ""), "Tencent", "QQMusic",
                       "QQMusicServiceConfig.ini")
    if not os.path.exists(ini):
        raise AppError("找不到 QQ 音乐配置文件：\n%s\n请先启动并登录 QQ 音乐。" % ini)
    with open(ini, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if line.startswith("Uin=") and line[4:].strip():
                return line[4:].strip()
    raise AppError("QQ 音乐配置文件里没有 Uin，可能尚未登录。")


def acquire_authst(log=lambda m: None):
    pids = qqmusic_pids()
    if not pids:
        raise AppError("没有发现运行中的 QQ 音乐。\n请启动 QQ 音乐桌面版并登录后重试。")
    for pid, name in pids:
        log("读取 %s 登录令牌（pid %d）…" % (name, pid))
        token = _scan_authst(pid)
        if token:
            return token
    raise AppError("未能在 QQ 音乐进程内存中找到 authst。\n"
                   "请确认：1) QQ 音乐已登录；2) 权限级别与本程序一致（都普通或都管理员）。")


# ------------------------------------------------------------------ 路径
def native_decryptor():
    path = os.path.join(resource_dir(), "bin", "qqdec.exe")
    return path if os.path.exists(path) else ""


def default_ffmpeg():
    local = os.path.join(resource_dir(), "bin", "ffmpeg.exe")
    if os.path.exists(local):
        return local
    return shutil.which("ffmpeg") or ""


def mask_uin(uin):
    """界面上只显示掩码，避免截图/录屏泄露账号。"""
    s = str(uin or "").strip()
    if len(s) <= 5:
        return s[:1] + "***" if s else "***"
    return s[:3] + "*" * (len(s) - 6) + s[-3:]


def check_environment(log=lambda m: None):
    ff = default_ffmpeg()
    if not ff or not os.path.exists(ff):
        return False, "缺少 ffmpeg（bin\\ffmpeg.exe），无法转码。"
    try:
        uin = read_uin()
    except AppError as exc:
        return False, str(exc)
    if not qqmusic_pids():
        return False, "未检测到运行中的 QQ 音乐，请先打开并登录。"
    mode = "原生解密" if native_decryptor() else "纯 Python 解密"
    return True, "已就绪（uin=%s / %s）" % (mask_uin(uin), mode)


def collect_files(paths):
    out = []
    seen = set()
    for p in paths:
        if os.path.isdir(p):
            for root, _dirs, names in os.walk(p):
                for name in sorted(names):
                    if name.lower().endswith(SOURCE_EXTS):
                        full = os.path.join(root, name)
                        if full.lower() not in seen:
                            seen.add(full.lower())
                            out.append(full)
        elif os.path.isfile(p) and p.lower().endswith(SOURCE_EXTS):
            if p.lower() not in seen:
                seen.add(p.lower())
                out.append(p)
    return out


# ------------------------------------------------------------------ musicex
def inspect_musicex(path):
    """只读文件头尾，返回 (mid, filename, audio_len)。非 musicex 抛 AppError。"""
    size = os.path.getsize(path)
    if size < 200:
        raise AppError("文件太小，不是有效的加密音频")
    with open(path, "rb") as fh:
        fh.seek(-8, os.SEEK_END)
        if fh.read(8) != MUSICEX_MAGIC:
            raise AppError("不是 musicex 加密文件（可能是明文音频或格式不支持）")
        fh.seek(max(0, size - 320))
        tail = fh.read()
    text = tail.decode("utf-16-le", "replace")
    m_mid = re.search(r"(00[0-9a-zA-Z]{12})", text)
    m_name = re.search(r"((?:[A-Z]+\d+)[0-9a-zA-Z]+\.m(?:gg|flac|mp4))", text)
    if not (m_mid and m_name):
        raise AppError("footer 里没解析到 mid / filename，格式可能已变更")
    footer_size = int.from_bytes(tail[-16:-12], "little") if len(tail) >= 16 else 0
    audio_len = size - footer_size
    if audio_len <= 0 or audio_len >= size:
        raise AppError("footer 长度异常（%d）" % footer_size)
    return m_mid.group(1), m_name.group(1), audio_len


def detect_fmt(head):
    if head[:3] == b"ID3":
        return "mp3"
    if head[:4] == b"fLaC":
        return "flac"
    if head[:4] == b"OggS":
        return "ogg"
    if head[4:8] == b"ftyp":
        return "m4a"
    if head[:2] in (b"\xff\xf2", b"\xff\xf3", b"\xff\xfb"):
        return "mp3"
    return "bin"


# ------------------------------------------------------------------ ID3
_ID3_FRAMES = (("title", "TIT2"), ("artist", "TPE1"), ("album", "TALB"))


def _id3_frame(frame_id, text):
    payload = b"\x01" + b"\xff\xfe" + text.encode("utf-16-le", "replace")
    return frame_id.encode("ascii") + len(payload).to_bytes(4, "big") + b"\x00\x00" + payload


def _id3_existing_size(data):
    if len(data) < 10 or data[:3] != b"ID3":
        return 0
    s = data[6:10]
    size = (s[0] << 21) | (s[1] << 14) | (s[2] << 7) | s[3]
    return 10 + size + (10 if data[5] & 0x10 else 0)


def write_id3(path, tags):
    """写入 ID3v2.3（UTF-16 文本帧），保留原有音频数据。返回是否写入。"""
    frames = b""
    for key, frame_id in _ID3_FRAMES:
        value = (tags or {}).get(key)
        if value:
            frames += _id3_frame(frame_id, str(value).strip())
    if not frames:
        return False
    with open(path, "rb") as fh:
        data = fh.read()
    audio = data[_id3_existing_size(data):]
    size = len(frames)
    header = b"ID3\x03\x00\x00" + bytes([(size >> 21) & 0x7F, (size >> 14) & 0x7F,
                                         (size >> 7) & 0x7F, size & 0x7F])
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(header)
        fh.write(frames)
        fh.write(audio)
    os.replace(tmp, path)
    return True


_LRC_TAG = re.compile(r"^\[(ti|ar|al):(.+?)\]\s*$", re.IGNORECASE)


_QUALITY_SUFFIX = re.compile(r"[_\s]*(?:EM|SQ|HQ|HR|MV|FLAC|MASTER|ATMOS|DOLBY)[_\s]*$",
                             re.IGNORECASE)


def _clean_tag(text):
    """把 QQ 音乐的文件名片段整理成可读标签。"""
    text = _QUALITY_SUFFIX.sub("", (text or "").strip())
    text = text.replace(" _ ", " / ").replace("_", " ")
    return re.sub(r"\s+", " ", text).strip()


def read_tags_for(src_path):
    """标签来源优先级：同名 .lrc（[ti:]/[ar:]/[al:]） → 文件名「歌手 - 歌名」。"""
    tags = {}
    base = os.path.splitext(src_path)[0]
    for ext in (".lrc", ".LRC"):
        lrc = base + ext
        if not os.path.exists(lrc):
            continue
        text = ""
        for enc in ("utf-8-sig", "utf-8", "gbk", "utf-16"):
            try:
                with open(lrc, "r", encoding=enc) as fh:
                    text = fh.read(8192)
                break
            except (UnicodeDecodeError, OSError):
                continue
        mapping = {"ti": "title", "ar": "artist", "al": "album"}
        for line in text.splitlines():
            m = _LRC_TAG.match(line.strip())
            if m:
                key = mapping.get(m.group(1).lower())
                if key and m.group(2).strip():
                    tags[key] = m.group(2).strip()
        break
    name = os.path.basename(base).strip()
    if " - " in name:
        artist, title = name.split(" - ", 1)
    elif "-" in name:
        artist, title = name.split("-", 1)
    else:
        artist, title = "", name
    if not tags.get("title") and title.strip():
        tags["title"] = _clean_tag(title)
    if not tags.get("artist") and artist.strip():
        tags["artist"] = _clean_tag(artist)
    return tags


def tags_summary(tags):
    parts = []
    for key, label in (("title", "标题"), ("artist", "歌手"), ("album", "专辑")):
        if tags.get(key):
            parts.append("%s=%s" % (label, tags[key]))
    return " / ".join(parts) or "（无）"


# ------------------------------------------------------------------ 转换器
class Converter(object):
    """线程安全的转换器；可用多线程并发调用 convert_one()。"""

    def __init__(self, ffmpeg=None, bitrate="320k", write_tags=True, log=lambda m: None):
        self.ffmpeg = ffmpeg or default_ffmpeg()
        self.bitrate = bitrate
        self.write_tags = write_tags
        self.log = log
        self.work_root = os.path.join(data_dir(), "work")
        os.makedirs(self.work_root, exist_ok=True)
        self._lock = threading.Lock()
        self._uin = None
        self._authst = None
        self._ekey_cache = {}

    # -------------------------------------------------- 凭据
    def _credentials(self, refresh=False):
        with self._lock:
            if refresh:
                self._authst = None
                self._ekey_cache.clear()
            if self._uin is None:
                self._uin = read_uin()
            if self._authst is None:
                self._authst = acquire_authst(self.log)
            return self._uin, self._authst

    def _ekey(self, mid, filename):
        cache_key = (mid, filename)
        with self._lock:
            if cache_key in self._ekey_cache:
                return self._ekey_cache[cache_key]
        uin, authst = self._credentials()
        info = qekey.fetch_ekey(mid, filename, uin=uin, authst=authst,
                                login_type="3", platform="27")
        value = info["ekey"]
        with self._lock:
            self._ekey_cache[cache_key] = value
        return value

    # -------------------------------------------------- 解密
    def _decrypt(self, src_path, audio_len, ekey_str, out_path, job_dir):
        raw_key = qmc2.derive_key(ekey_str)
        native = native_decryptor()
        if native:
            key_path = os.path.join(job_dir, "key.bin")
            with open(key_path, "wb") as fh:
                fh.write(raw_key)
            try:
                proc = subprocess.run([native, src_path, str(audio_len), key_path, out_path],
                                      capture_output=True, text=True, errors="ignore")
                if proc.returncode == 0 and os.path.exists(out_path):
                    return "原生"
                raise AppError("原生解密失败（%d）：%s"
                               % (proc.returncode, (proc.stderr or "").strip()[:300]))
            finally:
                try:
                    os.remove(key_path)
                except OSError:
                    pass
        with open(src_path, "rb") as fh:
            data = fh.read(audio_len)
        plain, _fmt = qmc2.decrypt_qmc2(data, ekey_str)
        with open(out_path, "wb") as fh:
            fh.write(plain)
        return "Python"

    # -------------------------------------------------- 单文件
    def convert_one(self, path, outdir=None, overwrite=True, label=""):
        try:
            return self._convert_one(path, outdir, overwrite, label)
        except AppError as exc:
            return Result(path, False, message=str(exc))
        except Exception as exc:
            return Result(path, False, message="%s: %s" % (type(exc).__name__, exc))

    def _convert_one(self, path, outdir, overwrite, label):
        prefix = (label + " ") if label else ""
        outdir = outdir or os.path.dirname(path) or "."
        os.makedirs(outdir, exist_ok=True)
        base = os.path.splitext(os.path.basename(path))[0]
        target = os.path.join(outdir, base + ".mp3")
        if os.path.exists(target) and not overwrite:
            return Result(path, False, target, "目标已存在，已跳过", "mp3")

        mid, fname, audio_len = inspect_musicex(path)
        self.log("%smid=%s  音频 %.1f MB" % (prefix, mid, audio_len / 1048576.0))

        try:
            ekey_str = self._ekey(mid, fname)
        except qekey.EKeyError:
            self.log("%sekey 获取失败，刷新登录令牌后重试…" % prefix)
            self._credentials(refresh=True)
            ekey_str = self._ekey(mid, fname)

        job_dir = os.path.join(self.work_root,
                               "job-%d-%d" % (os.getpid(), threading.get_ident()))
        os.makedirs(job_dir, exist_ok=True)
        try:
            plain_path = os.path.join(job_dir, "audio.bin")
            engine = self._decrypt(path, audio_len, ekey_str, plain_path, job_dir)
            self.log("%s解密完成（%s）" % (prefix, engine))

            with open(plain_path, "rb") as fh:
                fmt = detect_fmt(fh.read(16))
            if fmt == "bin":
                keep = target[:-4] + ".bin"
                shutil.move(plain_path, keep)
                raise AppError("解密成功但无法识别音频格式（已保留 %s）" % keep)

            if fmt == "mp3":
                if os.path.exists(target):
                    os.remove(target)
                shutil.move(plain_path, target)
                out_fmt = "MP3（原样）"
            else:
                tmp_mp3 = os.path.join(job_dir, "out.mp3")
                cmd = [self.ffmpeg, "-hide_banner", "-y", "-v", "error",
                       "-i", plain_path, "-vn", "-ac", "2", "-ar", "48000",
                       "-c:a", "libmp3lame", "-b:a", self.bitrate, tmp_mp3]
                proc = subprocess.run(cmd, capture_output=True, text=True, errors="ignore")
                if proc.returncode != 0 or not os.path.exists(tmp_mp3):
                    raise AppError("转码失败（ffmpeg %d）\n%s"
                                   % (proc.returncode, (proc.stderr or "").strip()[-400:]))
                if os.path.exists(target):
                    os.remove(target)
                shutil.move(tmp_mp3, target)
                out_fmt = "%s → MP3 %s" % (fmt.upper(), self.bitrate)

            tags = {}
            if self.write_tags:
                tags = read_tags_for(path)
                try:
                    if write_id3(target, tags):
                        self.log("%s标签: %s" % (prefix, tags_summary(tags)))
                except OSError as exc:
                    self.log("%s写入 ID3 失败: %s" % (prefix, exc))
            return Result(path, True, target, out_fmt, fmt, tags)
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)


def default_jobs():
    """并发转码数：ffmpeg 单实例只用 1~2 线程，超订阅能明显提高吞吐。"""
    cpu = os.cpu_count() or 2
    return max(2, min(6, cpu))