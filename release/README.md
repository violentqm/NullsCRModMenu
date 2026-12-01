# Patched APK (download), previous build

> This is the first build. The current build (separate bottom-right Menu and panic buttons) was sent directly in chat. Build it yourself from `patched/lib/arm64-v8a/clashserverlua.so` using the main README.

`Nulls_v16_ModMenu_patched.apk` is split into 9 parts, because GitHub doesn't accept files over 100 MB. Download every `.part00`–`.part08` file into one folder, then join them:

**Windows (Command Prompt):**
```
copy /b Nulls_v16_ModMenu_patched.apk.part00+Nulls_v16_ModMenu_patched.apk.part01+Nulls_v16_ModMenu_patched.apk.part02+Nulls_v16_ModMenu_patched.apk.part03+Nulls_v16_ModMenu_patched.apk.part04+Nulls_v16_ModMenu_patched.apk.part05+Nulls_v16_ModMenu_patched.apk.part06+Nulls_v16_ModMenu_patched.apk.part07+Nulls_v16_ModMenu_patched.apk.part08 Nulls_v16_ModMenu_patched.apk
certutil -hashfile Nulls_v16_ModMenu_patched.apk SHA256
```

**Linux / Mac / Termux:**
```
cat Nulls_v16_ModMenu_patched.apk.part* > Nulls_v16_ModMenu_patched.apk
sha256sum Nulls_v16_ModMenu_patched.apk
```

The SHA-256 must match `SHA256SUMS.txt`:
`93046a9a250562771e4eb484c0bf6c07465b6f3696353ed23fd797a6d97e0d70`

If it doesn't match, a part is missing or incomplete, so download it again.

Uninstall the original Nulls app first: this APK is signed with a different key.
