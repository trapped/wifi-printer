//! Use libcups' own option grammar, including bare booleans, negations,
//! quotes, escaped spaces and repeated keys in the filter argument.
use std::ffi::{c_char, c_int, c_void, CStr, CString};
use std::ptr;

extern "C" {
    fn cupsParseOptions(s: *const c_char, n: c_int, options: *mut *mut c_void) -> c_int;
    fn cupsGetOption(key: *const c_char, n: c_int, options: *const c_void) -> *const c_char;
    fn cupsFreeOptions(n: c_int, options: *mut c_void);
}

pub struct Options {
    n: c_int,
    data: *mut c_void,
}

impl Options {
    pub fn parse(text: &str) -> Self {
        let text = CString::new(text).unwrap_or_default();
        let mut data = ptr::null_mut();
        // libcups allocates and owns the strings in the returned array.
        let n = unsafe { cupsParseOptions(text.as_ptr(), 0, &mut data) };
        Self { n, data }
    }

    pub fn get(&self, name: &str) -> &str {
        let Ok(name) = CString::new(name) else {
            return "";
        };
        let value = unsafe { cupsGetOption(name.as_ptr(), self.n, self.data) };
        if value.is_null() {
            return "";
        }
        // The array cannot be modified while borrowed, and the returned
        // string stays valid until cupsFreeOptions in Drop.
        unsafe { CStr::from_ptr(value) }.to_str().unwrap_or("")
    }
}

impl Drop for Options {
    fn drop(&mut self) {
        unsafe { cupsFreeOptions(self.n, self.data) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn filter_flags_and_quoted_titles() {
        let opts = Options::parse("TonerSave noSkipBlankPages");
        assert_eq!(opts.get("tonersave"), "true");
        assert_eq!(opts.get("SkipBlankPages"), "false");
        let opts =
            Options::parse(r#"document-name-supplied=My\ TonerSave title='x JamRecovery=On' "#);
        assert_eq!(opts.get("TonerSave"), "");
        assert_eq!(opts.get("JamRecovery"), "");
        assert_eq!(
            Options::parse("TonerSave noTonerSave").get("TonerSave"),
            "false"
        );
    }
}
