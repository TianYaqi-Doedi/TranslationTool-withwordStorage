#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 .app 打包成 zip：保留中文文件名和符号链接，方便直接发给别人。"""

import os
import stat
import zipfile


def add_to_zip(zf, src_root, path):
    arcname = os.path.relpath(path, src_root)
    st = os.lstat(path)
    compress = zipfile.ZIP_DEFLATED
    if stat.S_ISLNK(st.st_mode):
        info = zipfile.ZipInfo(arcname)
        info.create_system = 3
        info.external_attr = (st.st_mode & 0xFFFF) << 16
        info.compress_type = compress
        zf.writestr(info, os.readlink(path))
    elif stat.S_ISDIR(st.st_mode):
        info = zipfile.ZipInfo(arcname + "/")
        info.create_system = 3
        info.external_attr = (st.st_mode & 0xFFFF) << 16
        info.compress_type = compress
        zf.writestr(info, b"")
    else:
        info = zipfile.ZipInfo(arcname)
        info.create_system = 3
        info.external_attr = (st.st_mode & 0xFFFF) << 16
        info.compress_type = compress
        with open(path, "rb") as f:
            zf.writestr(info, f.read())


def main():
    app = "/Users/tianyaqi/Documents/Codex/2026-10-24/wei/outputs/翻译工具.app"
    out = "/Users/tianyaqi/Documents/Codex/2026-10-24/wei/outputs/翻译工具.zip"
    parent = os.path.dirname(app)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        add_to_zip(zf, parent, app)
        for root, dirs, files in os.walk(app):
            dirs.sort()
            files.sort()
            for name in dirs + files:
                add_to_zip(zf, parent, os.path.join(root, name))
    print("written:", out)


if __name__ == "__main__":
    main()
