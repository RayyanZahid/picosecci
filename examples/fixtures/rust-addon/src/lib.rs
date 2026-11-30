//! A C-callable function, enough to make a real shared library.

#[no_mangle]
pub extern "C" fn picosecci_add(a: i32, b: i32) -> i32 {
    a.wrapping_add(b)
}
