# dupclean — 程序目录重复文件清理

一个单文件、免安装的 Windows 命令行工具：扫描**程序所在目录**及其所有子目录，按文件内容找出重复文件（比如 `test.txt` 和 `test(1).txt`），**自动**只保留每组中修改时间最早的一份，其余清掉——全程不需要一条条确认。

内容相同才删；内容不同的同名副本（比如改过的 `report(1).txt`）一律保留。

## 快速开始

1. 把 `dupclean.exe` 放进需要清理的文件夹。
2. 双击运行（或在终端执行 `dupclean.exe`），程序以**自身所在目录**为扫描范围，扫完即删到回收站，最后停一下让你看结果。

```powershell
dupclean.exe                 # 直接清理：内容相同的组留最早一份，其余进回收站
dupclean.exe scan            # 只列清单，不动文件
dupclean.exe clean --dry-run # 预览"将要删除哪些"，不删
```

## 默认处理规则

```
发现 2 组内容重复文件，多余副本 4 个，约 300.1 KB
另有 1 个命名副本与原件内容不同，按规则全部保留
规则：每组保留修改时间最早的一份，其余 4 个移入回收站

待处理 4 个文件，可释放 300.1 KB
    1. 删除 bak\big(1).bin                               保留 big.bin
    2. 删除 sub\deep\test(2).txt                         保留 test.txt
    3. 删除 sub\test.txt                                 保留 test.txt
    4. 删除 test(1).txt                                  保留 test.txt

完成：4 个文件已移入回收站，释放 300.1 KB
```

- **内容完全一致**（SHA-256 相同）→ 只留 `mtime` 最早的那份，其余全部删除，不再询问。
- **内容不同**（含 `report.txt` / `report(1).txt` 这种）→ 全部保留，只做提示。
- 时间完全相同时，优先留不带 `(1)`/`- 副本`/`_copy` 后缀、目录层级更浅的那份。
- 默认删到**回收站**，随时可还原；`--purge` 才是永久删除。

## 参数

| 参数 | 说明 |
| --- | --- |
| `-r, --root <目录>` | 指定扫描目录，默认是 exe 所在目录 |
| `-n, --min-size <大小>` | 忽略小于该大小的文件，支持 `1k`/`1m`，默认跳过空文件 |
| `--include <通配>` | 只扫描匹配的文件，可重复，如 `--include *.txt` |
| `--exclude <通配>` | 排除匹配的文件或目录，可重复，如 `--exclude node_modules` |
| `--no-recursive` | 不进入子目录 |
| `--same-dir` | 只清理同一文件夹内的重复，不跨目录删 |
| `--keep <策略>` | `oldest`（默认，留最早）/ `newest` / `first` / `shortest` / `smart`（留不带副本后缀的） |
| `--dry-run` | 只演示，不删除 |
| `--confirm` | 删除前额外要一次总确认（默认不要） |
| `-i, --interactive` | 逐组手工挑选保留哪一份（旧版交互模式） |
| `--purge` | 永久删除（默认移入回收站） |
| `--no-by-name` | 不识别 `test(1).txt` 这类命名副本 |
| `--json` | 输出 JSON，便于脚本处理 |
| `--log <文件>` | 删除记录 CSV 路径，默认在 exe 目录下 |
| `--no-color` | 关闭彩色输出 |

需要人工把关时的用法：

```powershell
dupclean.exe scan                  # 先看清单
dupclean.exe clean --confirm       # 删前停一下
dupclean.exe clean -i              # 逐组挑保留哪一份
dupclean.exe clean --keep newest   # 改成留最新的一份
```

`-i` 模式下：回车 = 用方括号默认值（标 `← 建议保留` 的那份），输入编号 = 保留那份，`k` = 整组跳过，`q` = 退出且不删任何文件。

## 判断逻辑

1. 先按文件大小分组，只对大小相同的文件计算校验值（先比前 64 KB，再比完整 SHA-256），几万文件也很快。
2. 校验值相同 = 内容完全一致，归为一组，留最早的一份。
3. 另外识别 `test(1).txt`、`test（2）.txt`、`test - 副本.txt`、`test_copy.txt` 这类命名副本；内容不同时**只提示、不删**。

## 安全设计

- 默认走回收站，可随时还原；`--purge` 才是永久删除。
- 每次删除写入 `dupclean-undo.csv`（时间、被删文件、大小、保留的文件、扫描根目录），可据此追溯。
- 永远不处理 exe 自身和删除记录文件；跳过 `$Recycle.Bin`、`System Volume Information`、`.git`、`.svn` 以及符号链接/目录联接。
- 拒绝直接扫描磁盘根目录（如 `C:\`）；`--same-dir` 可彻底避免跨目录删除。
- 想先确认再删，加 `--confirm` 或 `--dry-run`。

## 退出码

| 码 | 含义 |
| --- | --- |
| 0 | 正常结束（含"没有重复文件"、"用户取消"） |
| 1 | 参数或路径错误、部分文件删除失败 |
| 130 | Ctrl+C 中断 |

## 从源码重新打包

```powershell
pip install pyinstaller pillow
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

产物为根目录下的 `dupclean.exe`（单文件，约 8 MB，无需安装 Python）。也可以直接运行源码：`python dupclean.py`。

## 文件结构

```
dupclean.exe            可直接运行的成品（单文件，见 Releases）
dupclean.py             源码
build.ps1               一键打包脚本
assets/dupclean.ico     图标（构建时由 tools/make_icon.py 生成）
assets/version_info.txt exe 版本信息
tools/make_icon.py      生成图标
```