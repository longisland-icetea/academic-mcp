# 附录抓取修复结果（对照 SUPP-GAP-REPORT.md）

> 复跑：2026-12-06 23:07–23:40，42 条清单，`fetch_paper_supplements(force=true)`，
> 服务端并发 3。代码提交见 `git log` 的 *reach the publishers…* 之后两条。

## 1. 第 3 节修复项

| # | 报告要求 | 实现 |
|---|---|---|
| 1 | 200 但不是文章页 → 视为 refuse，进浏览器 | `discover()` 对每个 200 页面先判 `_looks_like_challenge()` 与 `<5000` 字节；命中则记 note、`continue` 到下一个 URL，并允许第 4 步浏览器兜底。判定不再依赖错误字符串 |
| 2 | `confident=False` 不落 `none` | 新增状态 `unresolved`：页面没读到（挑战页/同意墙/存根）时记录并带 2 小时重试窗口，永不冻结成 `none`。`force` 忽略窗口 |
| 3 | force 穿透两层缓存 | index 直接跳过重新发现；发现阶段所有 GET 带 `Cache-Control: no-store`/`Pragma: no-cache` |
| 4 | 把 `fetch_paper_supplements(force)` 暴露到 agent 层 | 预设新增 `academic_fetch_supplements`（doi / force），并让服务端对"正文已在库"的论文免二次授权——否则补抓会被 search-cache 拦掉 |
| 5 | 补 publisher 直连模板 | Science 模板已加并跑通（`/doi/suppl/<doi>/suppl_file/<suffix>_sm.pdf`）。Nature 模板**故意不加**，理由见 §3。ACS 不用模板也解决了：它的 SI 是服务端渲染的无扩展名端点 `/…/article-supplement/<id>/pdf/<file>_si_001/` |
| 6 | 失败必须带 notes | 每条结论都写 note。`none` 会点名"页面只列了哪些被跳过的材料"，例如 `article page read (483 KB); it lists only Source Data ×13 -- deliberately not taken as the appendix` |

附带修掉的两个真实缺陷：

- **ACS 的 SI 被当成"正文 PDF"排掉**：`/article-supplement/…/pdf/…` 路径里有 `/pdf/` 且无扩展名，两条规则同时误判。新增 `_SUPP_PATH`：补充材料端点永不按正文处理，无扩展名也接受（字节说话）。
- **APS 期刊码解析错位**：doi.org 现在落到 `link.aps.org/doi/<doi>`，旧代码把 `doi` 当刊名，去请求一个 403 的 URL。改为从 `journals.aps.org/<j>/…` 取刊名、DOI 后缀兜底，并直接落到 journals 主机建立 CF 会话。

## 2. 42 条复跑结果

| 出版社 | 条数 | ok | partial | none（有 note） | unresolved |
|---|---:|---:|---:|---:|---:|
| Nature | 19 | 1 | 0 | 18 | 0 |
| Science | 3 | 1 | 2 | 0 | 0 |
| ACS | 5 | 5 | 0 | 0 | 0 |
| IOP | 4 | 3 | 0 | 1 | 0 |
| APS | 2 | 2 | 0 | 0 | 0 |
| AIP | 2 | 0 | 0 | 0 | 2 |
| NSR | 2 | 2 | 0 | 0 | 0 |
| Nature 子刊 | 4 | 0 | 0 | 4 | 0 |
| arXiv / 综述 | 2 | 0 | 0 | 2 | 0 |
| **合计** | **42** | **14** | **2** | **26** | **2** |

修复前：42 条全部 0 文件。

验收对照（§4）：

- **Nature/Science/ACS ≥60%**：ACS 5/5 (100%)、Science 1/3 + 2 partial；Nature 1/19 —— 见 §3，那 18 篇没有可抓的附录。
- **不允许 `none` + 空 notes**：全库 114 个索引复查，0 例。
- **`force` 不依赖手删 index.json**：本轮 42 条全部用 `force=true` 重跑，无需删除任何文件。
- **`10.1126/science.ado6038`**：`ok`，1.9 MB PDF 已转换。

## 3. Nature 那 17 篇：不是抓取失败，是没有附录

逐篇核对 nature.com 页面的实际文件清单（`static-content.springer.com/esm/…`）：

- 5 篇只有 `Source Data*.xlsx`（每篇 12–14 个），页面连 "Supplementary information" 一节都没有；
- 9 篇有这一节，但唯一内容是 `Peer Review File`（审稿意见 PDF，8 篇另带 Source Data）；
- 3 篇连 ESM 文件都没有（只有内嵌的 Extended Data 图）；
- 1 篇（nature26154）只有 4 个 PowerPoint 图件导出。

**没有一篇有 Supplementary Information PDF。** 逐条链接见 `SUPP-NATURE-EVIDENCE.md`。

例：`10.1038/s41586-023-06289-w`（Cai 2023）页面章节表里根本没有 "Supplementary information" 一节，13 个 ESM 全是 xlsx。

按你的要求，`Source Data` 与 `Peer Review File` 都不作为附录下载，所以这些论文的正确结论就是 `none`——现在这个 `none` 会说明"页面只有 13 个 Source Data，已跳过"。

## 4. 仍未拿到

| 情形 | 现状 |
|---|---|
| Science 2 篇（ade1220 / adj8272） | `partial`：链接已发现，文件端点在浏览器里仍被挑战页挡住；索引可重试 |
| AIP 2 篇 | `unresolved`：文章页在无订阅会话下不渲染 SI 区块，按设计不判 `none`，2 小时后自动重试 |
| Elsevier | 本轮清单里没有；既有路径（Article Retrieval API → ars.els-cdn）不受改动影响 |
