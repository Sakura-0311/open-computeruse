"""Source-only experimental Windows PNG encoder; Pillow remains the default.

No library is shipped or trusted in this prototype. Only a reviewed MSVC x64
artifact may later receive a literal SHA-256 here, after packaging/ABI gates.
"""
from contextlib import contextmanager, ExitStack
import ctypes
import hashlib
from io import BytesIO
import os
from pathlib import Path
import platform
import re
import stat
import struct
import threading
import zlib

MAX_EDGE=1536
MAX_PNG=8_000_000
MAX_DLL=32_000_000
ABI_VERSION=1
# Source-only prototype: no GNU POC DLL, hash, runtime path override or search.
EXPECTED_DLL_SHA256=None
_DLL_NAME="ocu_png_msvc_x64.dll"
_EXPERIMENT="OCU_EXPERIMENTAL_NATIVE_PNG"
_FAILURE_LIMIT=3


def _artifact_path():
    return Path(os.path.abspath(__file__)).parent / "_native" / _DLL_NAME


def _supported_platform():
    return os.name=="nt" and platform.machine().upper()=="AMD64" and ctypes.sizeof(ctypes.c_void_p)==8


def _plain_path(path):
    # Refuse any symlink/junction/reparse component, not just the filename.
    for part in (*reversed(path.parents),path):
        info=part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info,"st_file_attributes",0)&0x400:
            raise ValueError("Reparse path")
    if not stat.S_ISREG(path.lstat().st_mode):raise ValueError("Not a regular artifact")


@contextmanager
def _locked_artifact(path):
    """Hold parent directories against replacement and the DLL against write/delete.

    Only on Windows, after fixed-package-path verification; no path input API.
    """
    import msvcrt
    from ctypes import wintypes
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    create=k.CreateFileW;create.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE];create.restype=wintypes.HANDLE
    close=k.CloseHandle;close.argtypes=[wintypes.HANDLE];close.restype=wintypes.BOOL
    getinfo=k.GetFileInformationByHandle;getinfo.argtypes=[wintypes.HANDLE,ctypes.c_void_p];getinfo.restype=wintypes.BOOL
    class FileInfo(ctypes.Structure):
        _fields_=[("attrs",wintypes.DWORD),("created",wintypes.FILETIME),("access",wintypes.FILETIME),("write",wintypes.FILETIME),("serial",wintypes.DWORD),("high",wintypes.DWORD),("low",wintypes.DWORD),("links",wintypes.DWORD),("index_high",wintypes.DWORD),("index_low",wintypes.DWORD)]
    invalid=ctypes.c_void_p(-1).value
    def open_one(part,directory):
        # FILE_READ_ATTRIBUTES or GENERIC_READ; deny DELETE sharing for dirs,
        # deny WRITE and DELETE sharing for the actual artifact. Never follow reparse.
        handle=create(str(part),0x80 if directory else 0x80000000,3 if directory else 1,None,3,
                      0x00200000|(0x02000000 if directory else 0),None)
        if handle in (None,invalid):raise OSError("Artifact locking failed")
        info=FileInfo()
        if not getinfo(handle,ctypes.byref(info)) or info.attrs&0x400 or bool(info.attrs&0x10)!=directory:
            close(handle);raise ValueError("Artifact reparse or unexpected type")
        return handle,info
    with ExitStack() as stack:
        # Root-to-leaf locks ensure a directory cannot be swapped between hash and load.
        for part in reversed(path.parents):
            handle,_=open_one(part,True);stack.callback(close,handle)
        handle,info=open_one(path,False)
        if not 0 < ((info.high<<32)|info.low) <= MAX_DLL or info.links!=1:
            close(handle);raise ValueError("Artifact size or hardlink rejected")
        try:fd=msvcrt.open_osfhandle(handle,os.O_RDONLY|os.O_BINARY)
        except OSError:close(handle);raise
        with os.fdopen(fd,"rb") as source:
            yield source # descriptor owns the file handle through CDLL construction


def _pe_x64(data):
    if len(data)<64 or data[:2]!=b"MZ":return False
    offset=struct.unpack_from("<I",data,60)[0]
    # PE signature, machine AMD64, 64-bit optional-header magic.
    if not 64<=offset<=len(data)-26 or data[offset:offset+4]!=b"PE\0\0":return False
    optional_size,characteristics=struct.unpack_from("<HH",data,offset+20)
    return (struct.unpack_from("<H",data,offset+4)[0]==0x8664
            and characteristics&0x2002==0x2002 and 2<=optional_size<=len(data)-offset-24
            and struct.unpack_from("<H",data,offset+24)[0]==0x20B)


def _load_encoder():
    expected=EXPECTED_DLL_SHA256
    if not _supported_platform() or not isinstance(expected,str) or not re.fullmatch("[a-f0-9]{64}",expected):
        raise ValueError("No reviewed Windows x64 artifact")
    path=_artifact_path();_plain_path(path)
    with _locked_artifact(path) as source:
        data=source.read(MAX_DLL+1)
        if len(data)>MAX_DLL or hashlib.sha256(data).hexdigest()!=expected or not _pe_x64(data):
            raise ValueError("Artifact hash, size or architecture mismatch")
        # CDLL (not PyDLL) releases the GIL. Absolute path and System32-only
        # dependencies; no developer directory, current folder or PATH lookup.
        lib=ctypes.CDLL(str(path),winmode=0x800)
        version=lib.ocu_png_abi_version;version.argtypes=[];version.restype=ctypes.c_uint32
        if version()!=ABI_VERSION:raise ValueError("ABI mismatch")
        fn=lib.ocu_png_encode_v1
        pointer=ctypes.POINTER(ctypes.c_uint8)
        fn.argtypes=[pointer,ctypes.c_size_t,ctypes.c_uint32,ctypes.c_uint32,ctypes.c_uint8,ctypes.c_uint8,pointer,ctypes.c_size_t]
        fn.restype=ctypes.c_int64
        return fn


def _validate_png(data,raw,width,height,mode):
    from PIL import Image
    if not 0<len(data)<=MAX_PNG or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Invalid native PNG")
    # Only the narrow RGB/RGBA8 non-interlaced payload emitted by this ABI is
    # admissible: no arbitrary metadata, extra chunks or trailing bytes.
    if mode not in {"RGB","RGBA"} or not (0<width<=MAX_EDGE and 0<height<=MAX_EDGE):
        raise ValueError("Invalid native image shape")
    stride=1+width*(3 if mode=="RGB" else 4)
    scanline_budget=stride*height
    decoded_bytes=0
    decompressor=zlib.decompressobj()
    pos=8; seen_header=seen_data=seen_end=False
    while pos<len(data):
        if len(data)-pos<12:raise ValueError("Truncated PNG chunk")
        length=struct.unpack_from(">I",data,pos)[0]; end=pos+12+length
        if end>len(data):raise ValueError("PNG chunk bounds")
        kind=data[pos+4:pos+8]; body=data[pos+8:pos+8+length]
        if zlib.crc32(data[pos+4:pos+8+length])!=struct.unpack_from(">I",data,pos+8+length)[0]:
            raise ValueError("PNG chunk CRC")
        if kind==b"IHDR" and not seen_header and pos==8:
            if length!=13 or struct.unpack(">IIBBBBB",body)!=(width,height,8,2 if mode=="RGB" else 6,0,0,0):
                raise ValueError("PNG header mismatch")
            seen_header=True
        elif kind==b"IDAT" and seen_header and not seen_end:
            seen_data=True
            # PNG permits multiple IDAT chunks, but together they must contain
            # exactly one complete zlib stream and one filtered row per image row.
            # Bound allocation by the already validated dimensions, not the
            # compressed size or a malicious stream's expansion ratio.
            if decompressor.eof and body:
                raise ValueError("Unexpected data after PNG zlib stream")
            try:
                decoded=decompressor.decompress(body,scanline_budget-decoded_bytes+1)
            except zlib.error as exc:
                raise ValueError("Invalid PNG zlib stream") from exc
            if (decompressor.unused_data or decompressor.unconsumed_tail
                    or decoded_bytes+len(decoded)>scanline_budget):
                raise ValueError("PNG zlib data exceeds exact scanline budget")
            if any(value>4 for value in decoded[(-decoded_bytes)%stride::stride]):
                raise ValueError("Invalid PNG scanline filter")
            decoded_bytes+=len(decoded)
        elif kind==b"IEND" and seen_header and seen_data and not seen_end and length==0 and end==len(data):
            seen_end=True
        else:raise ValueError("Unexpected PNG chunk")
        pos=end
    if not seen_end:raise ValueError("Missing PNG end")
    if not decompressor.eof or decoded_bytes!=scanline_budget:
        raise ValueError("Incomplete PNG zlib stream or incorrect scanline size")
    # Pillow header check and complete pixel decode must verify this exact
    # already resized/cropped image. No metadata from the source image is passed.
    with Image.open(BytesIO(data),formats=["PNG"]) as output:
        if output.size!=(width,height) or output.mode!=mode:raise ValueError("Native PNG dimensions/mode mismatch")
        output.verify()
    with Image.open(BytesIO(data),formats=["PNG"]) as output:
        output.load()
        if output.tobytes()!=raw:raise ValueError("Native PNG pixel mismatch")
    return data


class _Encoder:
    def __init__(self):
        self._fn=None;self._failures=0;self._lock=threading.Lock()

    def attempt(self,image):
        # Unsupported input quietly takes Pillow, not a native failure.
        width,height=image.size;mode=image.mode
        if mode not in {"RGB","RGBA"} or image.info or not (0<width<=MAX_EDGE and 0<height<=MAX_EDGE):return None
        with self._lock:
            if self._failures>=_FAILURE_LIMIT:return None
            try:
                if self._fn is None:self._fn=_load_encoder()
                raw=image.tobytes();channels=3 if mode=="RGB" else 4
                if len(raw)!=width*height*channels:raise ValueError("Native input shape mismatch")
                incoming=(ctypes.c_uint8*len(raw)).from_buffer_copy(raw)
                outgoing=(ctypes.c_uint8*MAX_PNG)()
                length=self._fn(incoming,len(raw),width,height,channels,0,outgoing,MAX_PNG)
                if type(length) is not int or not 0<length<=MAX_PNG:raise ValueError("Native result length")
                data=_validate_png(ctypes.string_at(outgoing,length),raw,width,height,mode)
            except Exception:
                self._failures+=1
                return None
            self._failures=0
            return data


_encoder=_Encoder()


def encode_capture_png(image):
    """Capture-side PNG only, operating on the same post-resize Pillow image."""
    if os.environ.get(_EXPERIMENT)=="1" and _supported_platform():
        native=_encoder.attempt(image)
        if native is not None:return native
    with BytesIO() as output:
        image.save(output,"PNG",compress_level=3)
        return output.getvalue()
