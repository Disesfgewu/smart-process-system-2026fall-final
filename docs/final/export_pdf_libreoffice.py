"""以 LibreOffice（UNO）開啟 DOCX、更新所有目錄／圖表目錄後匯出 PDF。

用法（WSL）：/usr/bin/python3 lo_export.py <in.docx> <out.pdf>
需先以 headless 方式啟動 soffice 並監聽 2002 埠。
"""
import sys
import time

import uno
from com.sun.star.beans import PropertyValue


def prop(name, value):
    p = PropertyValue()
    p.Name, p.Value = name, value
    return p


def main(src: str, dst: str) -> None:
    local = uno.getComponentContext()
    resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
    for _ in range(60):
        try:
            ctx = resolver.resolve("uno:socket,host=127.0.0.1,port=2002;urp;StarOffice.ComponentContext")
            break
        except Exception:
            time.sleep(1)
    else:
        raise SystemExit("cannot connect to soffice")
    desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
    doc = desktop.loadComponentFromURL(uno.systemPathToFileUrl(src), "_blank", 0, (prop("Hidden", True),))
    # 兩輪：第一輪產生目錄後頁碼位移，第二輪以最終版面重算頁碼
    for _ in range(2):
        doc.getTextFields().refresh()
        idx = doc.getDocumentIndexes()
        for i in range(idx.getCount()):
            idx.getByIndex(i).update()
        doc.refresh()
    idx = doc.getDocumentIndexes()
    print("indexes:", idx.getCount())
    for i in range(idx.getCount()):
        ix = idx.getByIndex(i)
        text = ix.getAnchor().getString()
        print(f"  index {i}: {ix.getServiceName() if hasattr(ix, 'getServiceName') else ''} lines={text.count(chr(10)) + 1} head={text[:40]!r}")
    controller = doc.getCurrentController()
    pages = controller.getPropertyValue("PageCount") if controller else -1
    print("pages:", pages)
    doc.storeToURL(uno.systemPathToFileUrl(dst), (prop("FilterName", "writer_pdf_Export"),))
    doc.close(True)
    print("exported", dst)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
