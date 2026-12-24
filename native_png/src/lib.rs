//! Experimental RGB/RGBA8, bounded memory-only encoder. Never accepts handles,
//! paths, credentials, arbitrary commands or image metadata.
use std::{io::Cursor, panic::{catch_unwind, AssertUnwindSafe}, slice};
const MAX_EDGE:u32=1536;
const MAX_PNG:usize=8_000_000;
fn validate(len:usize,w:u32,h:u32,c:u8,cap:usize)->bool {
    w>0 && h>0 && w<=MAX_EDGE && h<=MAX_EDGE &&
    matches!(c,3|4) && (w as usize).checked_mul(h as usize).and_then(|v|v.checked_mul(c as usize))==Some(len) &&
    cap>0 && cap<=MAX_PNG
}
fn encode(input:&[u8],w:u32,h:u32,c:u8,compression:u8,out:&mut [u8])->Result<usize,i64>{
    if !validate(input.len(),w,h,c,out.len()) {return Err(-1)}
    let mut cursor=Cursor::new(out);
    {
        let mut enc=png::Encoder::new(&mut cursor,w,h);
        enc.set_color(if c==3 {png::ColorType::Rgb} else {png::ColorType::Rgba});
        enc.set_depth(png::BitDepth::Eight);
        enc.set_compression(match compression {0=>png::Compression::Fast,1=>png::Compression::Balanced,_=>return Err(-1)});
        let mut writer=enc.write_header().map_err(|_|-2i64)?;
        writer.write_image_data(input).map_err(|_|-2i64)?;
        writer.finish().map_err(|_|-2i64)?;
    }
    Ok(cursor.position() as usize)
}
/// Exact ABI generation: reject an older/different library before encoding.
#[no_mangle]
pub extern "C" fn ocu_png_abi_version() -> u32 { 1 }

/// Returns positive encoded length or strictly negative error; never consumes
/// an output buffer after an error. Python must own readable input/writable
/// output for the entire call; pointers cannot be authenticated by a C ABI.
/// Input and output must not alias. No cross-ABI allocation or escaping pointer.
#[no_mangle]
pub unsafe extern "C" fn ocu_png_encode_v1(
    ptr:*const u8,len:usize,w:u32,h:u32,c:u8,compression:u8,out:*mut u8,cap:usize
)->i64 {
    if ptr.is_null() || out.is_null() || !validate(len,w,h,c,cap) || compression>1 {return -1}
    let a=ptr as usize;let b=out as usize;
    let Some(a_end)=a.checked_add(len) else{return -1};
    let Some(b_end)=b.checked_add(cap) else{return -1};
    if a<b_end && b<a_end{return -1}
    let result=catch_unwind(AssertUnwindSafe(|| {
        let input=unsafe {slice::from_raw_parts(ptr,len)};
        let output=unsafe {slice::from_raw_parts_mut(out,cap)};
        encode(input,w,h,c,compression,output)
    }));
    match result {Ok(Ok(n)) if n>0 && n<=cap=>n as i64,Ok(Err(e))=>e,_=>-3}
}
#[cfg(test)]
mod tests {
 use super::*;
 #[test]fn invalid_lengths(){assert!(!validate(2,1,1,3,10));assert!(!validate(3,0,1,3,10));assert!(!validate(3,1,1,3,MAX_PNG+1));assert!(!validate(4,1,1,2,10));}
 #[test]fn bounded_output(){let mut out=[0u8;5];assert!(encode(&[1,2,3],1,1,3,0,&mut out).is_err());}
 #[test]fn rgb_rgba(){for c in [3,4]{for compression in [0,1]{let data=vec![42;c as usize*3];let mut out=vec![0;4096];let n=encode(&data,3,1,c,compression,&mut out).unwrap();assert_eq!(&out[..8],b"\x89PNG\r\n\x1a\n");assert!(n<=out.len());}}}
 #[test]fn rejects_overlap(){let mut v=[0u8;20];let p=v.as_mut_ptr();assert_eq!(unsafe{ocu_png_encode_v1(p,3,1,1,3,0,p,20)},-1);}
}
