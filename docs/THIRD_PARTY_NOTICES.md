# 第三方依赖

此处记录 Windows 和 macOS 构建所用的 Python 运行时、依赖和打包工具。依赖版本固定在项目的 requirements 文件中。`licenses/` 收录可从实际构建环境取得的许可文件，各许可文件属于其对应项目。

| 组件 | 用途 | 项目 |
| --- | --- | --- |
| CPython、Tcl/Tk | 运行时与桌面界面 | [Python](https://www.python.org/psf/license/) · [Tcl/Tk](https://www.tcl-lang.org/software/tcltk/license.html) |
| Pillow | 卡图、截图和界面资源 | [Pillow](https://github.com/python-pillow/Pillow) |
| pystray、six | 托盘和兼容模块 | [pystray 0.19.5](https://github.com/moses-palmer/pystray/tree/v0.19.5) · [six](https://github.com/benjaminp/six) |
| openpyxl、et_xmlfile、xlrd、XlsxWriter | Excel 读写 | [openpyxl](https://pypi.org/project/openpyxl/) · [et_xmlfile](https://pypi.org/project/et-xmlfile/) · [xlrd](https://pypi.org/project/xlrd/) · [XlsxWriter](https://xlsxwriter.readthedocs.io/) |
| cryptography、cffi、pycparser | 更新清单签名、验签及依赖 | [cryptography](https://pypi.org/project/cryptography/) · [cffi](https://pypi.org/project/cffi/) · [pycparser](https://pypi.org/project/pycparser/) |
| PyNaCl、libsodium | Windows x86 和 Mac 更新包验签 | [PyNaCl](https://pynacl.readthedocs.io/) · [libsodium](https://doc.libsodium.org/) |
| PyObjC | macOS AppKit 浮窗、Quartz 窗口信息与 Vision 本地识别 | [PyObjC](https://pyobjc.readthedocs.io/) |
| PyInstaller 及其构建依赖 | 生成独立 EXE 和 macOS 应用 | [PyInstaller 许可](https://pyinstaller.org/en/stable/license.html) |
| xlwt | 生成测试数据 | [xlwt](https://pypi.org/project/xlwt/) |

游戏内容和网站快照另见数据来源。项目源码许可证由项目作者另行确定。 [数据来源](DATA_SOURCES.md)
