# 使用恒瑞 BabelDOC fork

BabelDOC 0.7.1 排版时，译文放不下原文框就先按 5% 一档缩小字号，缩到 0.7 以下才扩框。CRF 表格里的短标签（如 Site Name → 研究中心名称）中文比英文宽，结果被缩到 6.5pt 左右，有的还会折行。BabelDOC 和 pdf2zh-next 都没有配置项能改变这个行为。

所以应用改用恒瑞 fork（`.forks/babeldoc`，分支 `hengrui/0.7.1`，说明见其中的 `FORK.md`）。fork 在 0.7.1 上新增了 `expand_before_shrink` 选项：先保持字号往右、往下扩框，扩框时把表格线当作障碍物，仍放不下才缩小字号。另外，排成一行的译文会稍微上移，避免压到紧贴原文下方的表格线；段落识别把标题和字号更小的副标题合成一段时，译文在字号变化处换行。选项默认关闭，关闭时输出和上游一致。

0.7.1+hengrui.4 又新增两个选项，处理表格单元格里折行的文字。版面模型通常不给表格里的文字生成文本框，BabelDOC 就把单元格的每一行当成一段单独翻译，窄列表头（如折成 `Star / t / Dat / e` 的 Start Date）会译成"星 t 数据 e"这类碎片。`merge_cell_lines` 把同一单元格里上下相接的行合成一段，行与行之间补空格（`Star t Dat e`）；`glossary_ignore_whitespace` 在术语匹配时再去掉空白匹配一次，让这种被拆开的词也能命中术语库。CRF 全文有 67 页、484 处单元格因此合成一段。后端按应用配置项 `BABELDOC_MERGE_CELL_LINES`、`BABELDOC_GLOSSARY_IGNORE_WHITESPACE`（都默认开）写入同名环境变量。

0.7.1+hengrui.7 新增 `keep_page_marks`：页眉页脚里的版本号、页码和页眉上的项目方案编号（页面标记）按原文字体和位置输出，不翻译，也不进入术语抽取；页脚日期照常翻译。后端按应用配置项 `BABELDOC_KEEP_PAGE_MARKS`（默认开）写入同名环境变量，并在每个任务开始时把项目方案编号写入 `BABELDOC_PAGE_MARK_TEXTS`。

0.7.1+hengrui.6 修正单元格合并：逗号这类矮小的字符被版面解析分到单独一行时，先按字体框把同一行的碎片左右拼回去，再做上下合并。否则碎片会单独翻译并画在整格译文上，整格还会少字，`Abnormal, Not Clinically Significant` 曾被译成“异常且有临床意义”。

0.7.1+hengrui.5 新增 `keep_glossaries_with_auto_extract`：开启自动抽取术语时，术语快照照常生效，并优先于自动抽取的术语，原因见 ADR 0003。后端按应用配置项 `BABELDOC_KEEP_GLOSSARIES_WITH_AUTO_EXTRACT`（默认开）写入同名环境变量。

CRF 全文 101 页实测：字号小于 9pt 的中文文字段从 393 处降到 29 处，最小字号从 3.0pt 升到 5.5pt，压线和超出页面的情况没有增加。

## 做法

- fork 的 wheel（Windows 和 Linux 各一个）提交在 `vendor/wheels/`，`pyproject.toml` 按平台用路径引用。离线也能构建，不依赖 fork 仓库的访问权限。
- pdf2zh-next 不认识这个选项。BabelDOC fork 在未显式传参时读环境变量 `BABELDOC_EXPAND_BEFORE_SHRINK`，后端在调用 pdf2zh-next 之前，按应用配置项 `BABELDOC_EXPAND_BEFORE_SHRINK`（默认开）写入这个环境变量。

## Considered Options

- **wheel 放在 fork 仓库的 GitHub Release**：仓库是私有的，`uv sync` 和 Docker 构建下载时都需要 token。
- **wheel 放在公司内部包仓库**：目前没有可用的。
- **只在 `Dockerfile` 里写死环境变量**：本地开发要另外设置，和其他配置项的用法不一致。

## Consequences

- 每次修改 fork 都要递增版本号 `0.7.1+hengrui.N`，重新构建两个 wheel，替换 `vendor/wheels/` 里的文件，更新 `pyproject.toml` 里的路径，然后执行 `uv lock`。每个版本会让 git 仓库增大约 26 MB。
- 只支持 Windows x86_64 和 Linux x86_64 两个平台（`pyproject.toml` 里的 `tool.uv.environments`）。
- 上游合并同样的改动、且 pdf2zh-next 支持该版本后，应切回官方 babeldoc，删除 `vendor/wheels/`，这个 ADR 随之作废。
