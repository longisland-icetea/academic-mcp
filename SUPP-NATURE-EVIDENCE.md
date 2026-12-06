# Nature 18 篇「没有附录」的证据

> 生成：2026-12-07。数据直接来自 nature.com 文章页的 ESM（`static-content.springer.com/esm/…`）文件清单。
> 判定标准：**只有标题为 "Supplementary Information" 的 PDF 才算附录**；`Source Data*.xlsx`（图数据）与 `Peer Review File`（审稿意见）不计入。

## A. 报告里判为缺口的 18 篇

| # | DOI / 文章页 | 页面上的 ESM 文件 | 结论 |
|---|---|---|---|
| 1 | [10.1038/s41586-023-06289-w](https://doi.org/10.1038/s41586-023-06289-w) | xlsx ×13（Source Data） | 无 SI |
| 2 | [10.1038/s41586-023-06536-0](https://doi.org/10.1038/s41586-023-06536-0) | xlsx ×12（Source Data） | 无 SI |
| 3 | [10.1038/s41586-023-07010-7](https://doi.org/10.1038/s41586-023-07010-7) | PDF ×1（Peer Review File (download PDF )） | 只有 Peer Review File，无 SI |
| 4 | [10.1038/s41586-024-08134-0](https://doi.org/10.1038/s41586-024-08134-0) | xlsx ×14（Source Data） | 无 SI |
| 5 | [10.1038/s41586-026-10101-w](https://doi.org/10.1038/s41586-026-10101-w) | PDF ×1（Peer Review File (download PDF )）；xlsx ×12（Source Data） | 只有 Peer Review File，无 SI |
| 6 | [10.1038/s41586-025-10048-4](https://doi.org/10.1038/s41586-025-10048-4) | PDF ×1（Peer Review File (download PDF )）；xlsx ×12（Source Data） | 只有 Peer Review File，无 SI |
| 7 | [10.1038/s41586-025-09777-3](https://doi.org/10.1038/s41586-025-09777-3) | xlsx ×13（Source Data） | 无 SI |
| 8 | [10.1038/s41586-025-08954-8](https://doi.org/10.1038/s41586-025-08954-8) | PDF ×1（Peer Review File (download PDF )）；xlsx ×4（Source Data） | 只有 Peer Review File，无 SI |
| 9 | [10.1038/s41586-022-04520-8](https://doi.org/10.1038/s41586-022-04520-8) | xlsx ×13（Source Data） | 无 SI |
| 10 | [10.1038/s41586-019-1226-z](https://doi.org/10.1038/s41586-019-1226-z) | **无任何 ESM 文件** | 无 SI |
| 11 | [10.1038/s41586-019-0957-1](https://doi.org/10.1038/s41586-019-0957-1) | **无任何 ESM 文件** | 无 SI |
| 12 | [10.1038/s41586-020-2085-3](https://doi.org/10.1038/s41586-020-2085-3) | **无任何 ESM 文件** | 无 SI |
| 13 | [10.1038/s41586-023-06452-3](https://doi.org/10.1038/s41586-023-06452-3) | PDF ×1（Peer Review File (download PDF )）；xlsx ×4（Source Data） | 只有 Peer Review File，无 SI |
| 14 | [10.1038/s41586-025-10049-3](https://doi.org/10.1038/s41586-025-10049-3) | PDF ×1（Peer Review file (download PDF )）；xlsx ×4（Source Data） | 只有 Peer Review File，无 SI |
| 15 | [10.1038/s41586-024-08116-2](https://doi.org/10.1038/s41586-024-08116-2) | PDF ×1（Peer Review File (download PDF )）；xlsx ×5（Source Data） | 只有 Peer Review File，无 SI |
| 16 | [10.1038/s41586-021-04171-1](https://doi.org/10.1038/s41586-021-04171-1) | PDF ×1（Peer Review File (download PDF )）；xlsx ×12（Source Data） | 只有 Peer Review File，无 SI |
| 17 | [10.1038/s41586-026-11274-0](https://doi.org/10.1038/s41586-026-11274-0) | PDF ×1（Peer Review File (download PDF )）；xlsx ×4（Source Data） | 只有 Peer Review File，无 SI |
| 18 | [10.1038/nature26154](https://doi.org/10.1038/nature26154) | 其他 ×4（PowerPoint slide f） | 无 SI |

合计：**5** 篇页面连 "Supplementary information" 一节都没有（只有 Source Data xlsx）；**9** 篇有这一节但唯一内容是 **Peer Review File**；**3** 篇连 ESM 都没有；**1** 篇只有 4 个 PPT（Springer 的图件导出）。**没有一篇有 Supplementary Information PDF。**

## B. 对照：同一条代码路径能拿到的 Nature 系 SI

同一批代码在 Nature 系论文上正常产出（本地已转换，路径可直接 `ls`），说明失败不是解析能力问题：

| DOI | 拿到什么 | 大小 | 本地文件 |
|---|---|---|---|
| [10.1038/s41586-020-2092-4](https://doi.org/10.1038/s41586-020-2092-4) | Supplementary Information | 0.6 MB | `/home/cxxiao/data/academic/supp/10.1038_s41586-020-2092-4/01_Supplementary_Information.pdf` |
| [10.1038/s41586-021-03853-0](https://doi.org/10.1038/s41586-021-03853-0) | Supplementary Information | 6.1 MB | `/home/cxxiao/data/academic/supp/10.1038_s41586-021-03853-0/01_Supplementary_Information.pdf` |
| [10.1038/s41586-022-04472-z](https://doi.org/10.1038/s41586-022-04472-z) | Supplementary Information | 0.7 MB | `/home/cxxiao/data/academic/supp/10.1038_s41586-022-04472-z/01_Supplementary_Information.pdf` |
| [10.1038/s41586-024-07438-5](https://doi.org/10.1038/s41586-024-07438-5) | Supplementary Information | 18.6 MB | `/home/cxxiao/data/academic/supp/10.1038_s41586-024-07438-5/01_Supplementary_Information.pdf` |
| [10.1038/s41563-019-0296-5](https://doi.org/10.1038/s41563-019-0296-5) | Supplementary Information | 2.5 MB | `/home/cxxiao/data/academic/supp/10.1038_s41563-019-0296-5/01_Supplementary_Information.pdf` |
| [10.1038/s41467-025-64285-2](https://doi.org/10.1038/s41467-025-64285-2) | Supplementary Information | 0.8 MB | `/home/cxxiao/data/academic/supp/10.1038_s41467-025-64285-2/01_Supplementary_Information.pdf` |

## C. 自己核一遍

**动作一**：打开任意一篇的 DOI 链接，在正文/侧栏的章节导航里找 "Supplementary information"：

**动作二**：直接点开 ESM 文件看它是什么类型——下面四个例子覆盖了全部情形：

- **10.1038/s41586-023-06289-w** — 13 个 xlsx，全是 Source Data Fig. N → 下载到的是数据表
  <https://static-content.springer.com/esm/art%3A10.1038%2Fs41586-023-06289-w/MediaObjects/41586_2023_6289_MOESM1_ESM.xlsx>
- **10.1038/s41586-024-08116-2** — MOESM1 是 Peer Review File（审稿意见），其余 5 个是 xlsx
  <https://static-content.springer.com/esm/art%3A10.1038%2Fs41586-024-08116-2/MediaObjects/41586_2024_8116_MOESM1_ESM.pdf>
- **10.1038/s41586-019-0957-1** — 连 ESM 都没有，只有内嵌 Extended Data 图 → 页面本身
  <https://www.nature.com/articles/s41586-019-0957-1>
- **10.1038/nature26154** — 4 个 PPT，Springer 的"图件导出"
  <https://static-content.springer.com/esm/art%3A10.1038%2Fnature26154/MediaObjects/41586_2018_BFnature26154_MOESM1_ESM.ppt>

> 每篇的判定也写在本地 `<data_dir>/supp/<doi_key>/index.json` 的 `notes` 里，可 `cat` 对照。
