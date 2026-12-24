"""Source-only native PNG wrapper tests. No real DLL, screen, or profile access."""
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
import ctypes
import hashlib
import os
import struct
import zlib
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from PIL import Image
from open_computeruse import native_png as n


def pillow_png(image):
    with BytesIO() as output:image.save(output,"PNG",compress_level=3);return output.getvalue()


def fake_encoder(payload):
    def write(_in,_len,w,h,c,compression,out,cap):
        if len(payload)>cap:return -2
        ctypes.memmove(out,payload,len(payload));return len(payload)
    return Mock(side_effect=write)


def fake_pe():
    b=bytearray(128);b[:2]=b"MZ";struct.pack_into("<I",b,60,64);b[64:68]=b"PE\0\0"
    struct.pack_into("<H",b,68,0x8664);struct.pack_into("<HH",b,84,40,0x2002);struct.pack_into("<H",b,88,0x20B);return bytes(b)


class NativePngTests(TestCase):
    def test_default_exact_pillow_and_untrusted_optin_never_loads(self):
        with Image.new("RGB",(5,4),"orange") as image,patch.object(n,"_encoder",n._Encoder()),patch.object(n,"_supported_platform",return_value=True),patch.object(n.ctypes,"CDLL") as load:
            with patch.dict(os.environ,{n._EXPERIMENT:"0"}):self.assertEqual(n.encode_capture_png(image),pillow_png(image))
            with patch.dict(os.environ,{n._EXPERIMENT:"1"}):self.assertEqual(n.encode_capture_png(image),pillow_png(image))
            load.assert_not_called()
    def test_rgb_and_rgba_native_exact_pixels_and_fallback(self):
        for mode,color in (("RGB",(20,70,190)),("RGBA",(11,32,95,0))):
            with Image.new(mode,(5,4),color) as image,patch.object(n,"_supported_platform",return_value=True),patch.object(n,"_encoder",n._Encoder()),patch.dict(os.environ,{n._EXPERIMENT:"1"}):
                fn=fake_encoder(pillow_png(image))
                with patch.object(n,"_load_encoder",return_value=fn):self.assertEqual(n.encode_capture_png(image),pillow_png(image))
                fn.assert_called_once()
                other=Image.new(mode,image.size,(0,0,0) if mode=="RGB" else (0,0,0,0))
                bad=fake_encoder(pillow_png(other));other.close();n._encoder._fn=bad
                self.assertEqual(n.encode_capture_png(image),pillow_png(image))
                self.assertEqual(n._encoder._failures,1)
    def test_breaker_and_success_resets_failures(self):
        with Image.new("RGB",(2,2),"orange") as image:
            enc=n._Encoder(); fn=Mock(return_value=-1);enc._fn=fn
            for _ in range(2):self.assertIsNone(enc.attempt(image))
            self.assertEqual(enc._failures,2)
            enc._fn=fake_encoder(pillow_png(image));self.assertEqual(enc.attempt(image),pillow_png(image));self.assertEqual(enc._failures,0)
            enc._fn=fn;fn.reset_mock()
            for _ in range(8):self.assertIsNone(enc.attempt(image))
            self.assertEqual(fn.call_count,3)
            self.assertEqual(enc._failures,3)
    def test_output_structure_size_and_unsupported_input(self):
        with Image.new("RGB",(2,2),"orange") as im:
            raw=im.tobytes();valid=pillow_png(im)
            for bad in (valid+b"extra",valid[:-1],b"x",valid[:35]+bytes([valid[35]^1])+valid[36:]):
                with self.assertRaises(Exception):n._validate_png(bad,raw,2,2,"RGB")
            with self.assertRaises(Exception):n._validate_png(valid,raw,3,2,"RGB")
            enc=n._Encoder();enc._fn=Mock(return_value=n.MAX_PNG+1);self.assertIsNone(enc.attempt(im))
            im.info["icc_profile"]=b"fake"
            enc._fn.reset_mock();self.assertIsNone(enc.attempt(im));enc._fn.assert_not_called()
        with Image.new("L",(2,2)) as im:
            enc=n._Encoder();enc._fn=Mock();self.assertIsNone(enc.attempt(im));enc._fn.assert_not_called()
    def test_exact_filtered_scanline_stream_across_idat_chunks(self):
        def chunk(kind, data):
            return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data))
        with Image.new("RGB",(2,2),"orange") as im:
            raw=im.tobytes()
            valid=pillow_png(im)
            header=valid[:33]
            length=struct.unpack_from(">I",valid,33)[0]
            self.assertEqual(valid[37:41],b"IDAT")
            body=valid[41:41+length]
            filtered=zlib.decompress(body)
            end=chunk(b"IEND",b"")
            def result(*parts):
                return header+b"".join(chunk(b"IDAT",part) for part in parts)+end
            for split in range(len(body)+1):
                self.assertEqual(n._validate_png(result(body[:split],body[split:]),raw,2,2,"RGB"),result(body[:split],body[split:]))
            for invalid in (result(body+b"EXTRA_SYNTHETIC_PAYLOAD"),
                            result(body,b"extra"),result(body,zlib.compress(b"")),
                            result(body[:-1]),result(zlib.compress(filtered[:-1])),
                            result(zlib.compress(filtered+b"extra")),
                            result(zlib.compress(bytes([5])+filtered[1:]))):
                with self.assertRaises(ValueError):n._validate_png(invalid,raw,2,2,"RGB")

    def test_missing_bad_hash_wrong_arch_abi_never_execute_unknown_dll(self):
        pe=fake_pe()
        @contextmanager
        def locked(_path):yield BytesIO(pe)
        with patch.object(n,"_supported_platform",return_value=True),patch.object(n,"_plain_path"),patch.object(n,"_locked_artifact",side_effect=locked),patch.object(n.ctypes,"CDLL") as load:
            with patch.object(n,"EXPECTED_DLL_SHA256","b"*64),self.assertRaises(ValueError):n._load_encoder()
            load.assert_not_called()
            with patch.object(n,"EXPECTED_DLL_SHA256",hashlib.sha256(pe).hexdigest()),patch.object(n,"_pe_x64",return_value=False),self.assertRaises(ValueError):n._load_encoder()
            load.assert_not_called()
            with patch.object(n,"EXPECTED_DLL_SHA256",hashlib.sha256(pe).hexdigest()):
                load.return_value.ocu_png_abi_version.return_value=99
                with self.assertRaises(ValueError):n._load_encoder()
                load.assert_called_once_with(str(n._artifact_path()),winmode=0x800)
                load.return_value.ocu_png_abi_version.return_value=1
                fn=n._load_encoder();self.assertIs(fn,load.return_value.ocu_png_encode_v1)
                self.assertEqual(fn.restype,ctypes.c_int64)
    def test_path_reparse_rejected_before_loader(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"fixture.dll";path.write_bytes(b"mock")
            n._plain_path(path)
            real=Path.lstat
            def lstat(p,*a,**kw):
                if p==path:return type("Stat",(),{"st_mode":0o100644,"st_file_attributes":0x400})()
                return real(p,*a,**kw)
            with patch.object(Path,"lstat",lstat),self.assertRaises(ValueError):n._plain_path(path)
